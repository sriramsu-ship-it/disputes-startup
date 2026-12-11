"""Offline stand-in (offline-heuristic-0.2) reading account-status and balance letters (batch 2, R-60 / R-61).
Measured on newly generated cases (seeds below are not the frozen sets' seeds). ALL DATA SYNTHETIC."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from test_agents_helpers import write_sor
from disputes.agents import offline
from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.workflow import pipeline
from synthgen import balance as synth_balance
from synthgen import multicat
from synthgen import status as synth_status

DEV_SEED = 777      # not 20261206 (t1_frozen_v1) or 20261208 (t1_frozen_v2)


def _cls(text: str, free_text: str = "") -> list[str]:
    return offline.classify({"bureau_free_text": free_text,
                             "documents": [{"source_id": "A1", "file_name": "letter.txt", "metadata": {}, "text": text}]})["categories"]


@pytest.mark.parametrize("text,want", [
    ("My account is up to date, so it should not be reported as delinquent.", ["ACCOUNT_STATUS"]),
    ("The date of first delinquency on this account is wrong; I was first late in Mar 2026.", ["ACCOUNT_STATUS"]),
    ("I paid off this charged-off account on 5 Mar 2026, so it should no longer show a charge-off.", ["ACCOUNT_STATUS"]),
    ("I opened this account on 1 Oct 2024, not on 11 Nov 2024.", ["ACCOUNT_STATUS"]),
    ("You sold this account to someone else, so you should not be reporting it at all.", ["ACCOUNT_STATUS"]),
    ("I paid $117.00 on 29 May 2026 but the balance you report, $4,952.76, does not include it.", ["BALANCE"]),
    ("I am not behind, so the past due amount of $244.00 is wrong.", ["BALANCE"]),
    ("I made a payment of $941.00 on 19 May 2026 and it is not reflected.", ["BALANCE"]),
    ("My June 2026 payment was made on time.", ["PAYMENT_HISTORY"]),
    ("The June 2026 installment was paid in full and on time.", ["PAYMENT_HISTORY"]),
    ("I never applied for credit with you.", ["UNCERTAIN"]),
])
def test_status_balance_and_payment_sentences(text, want):
    assert _cls(text) == want


def test_bureau_free_text_names_the_categories():
    assert _cls("", "CONSUMER DISPUTES DATE OPENED/CLOSED") == ["ACCOUNT_STATUS"]
    assert _cls("", "CONSUMER DISPUTES ACCOUNT STATUS AND CURRENT BALANCE AND PAYMENT HISTORY") == [
        "ACCOUNT_STATUS", "BALANCE", "PAYMENT_HISTORY"]


def _view(env):
    a = env["acdv"]
    return {"bureau_free_text": a["free_text"],
            "documents": [{"source_id": x["attachment_id"], "file_name": x["file_name"], "metadata": x["metadata"],
                           "text": x["extracted_text"]} for x in a["attachments"]]}


def test_reader_classifies_new_stratum_letters_by_their_categories():
    """Every letter of a fresh status, balance and multi-category stratum is read as its own category set."""
    parts = [synth_status.build_status_cases(DEV_SEED, 2), synth_balance.build_balance_cases(DEV_SEED, 2),
             multicat.build_multicat_cases(DEV_SEED, 2)]
    wrong = [(l["scenario"], offline.classify(_view(e))["categories"])
             for p in parts for e, l in zip(p["acdvs"], p["labels"])
             if offline.classify(_view(e))["categories"] != sorted(l["categories"])]
    assert wrong == []


# ---------------------------------------------------------------- claim mapping against R-60 / R-61 evidence
def _ev(account=None, cycle=None, months=("2026-06",)):
    ev = [{"evidence_id": "EV-ACDV", "kind": "acdv", "content": {"disputed_months": list(months)}}]
    if account is not None:
        ev.append({"evidence_id": "EV-ACCOUNT", "kind": "account", "content": account})
    if cycle is not None:
        ev.append({"evidence_id": "EV-CYCLE-2026-06", "kind": "cycle", "content": {"cycle_month": "2026-06", **cycle}})
    return ev


def _map(quote, ev, months=()):
    out = offline.map_claims({"claims": [{"claim_id": "CL-1", "quote": quote, "text": quote, "source_id": "A1",
                                          "claim_type": "ACCOUNT_STATUS", "months": list(months)}], "evidence": ev})
    return out["mappings"][0]


ACCT = {"status_history": [{"entry_id": "H1", "status": "CURRENT", "effective_date": "2024-10-01"}],
        "date_opened": "2024-10-01", "date_closed": None, "date_paid": None, "dofd": None}
CYC = {"cycle_date": "2026-06-15", "reported_account_status": "CURRENT", "balance_cents": 250000,
       "reported_balance_cents": 250000, "past_due_cents": 0, "reported_past_due_cents": 0}


def test_closed_claim_contradicted_by_current_status_history():
    m = _map("I closed this account before the June statement, but you still show it as open.", _ev(ACCT, CYC))
    assert m["finding"] == "CONTRADICTED" and m["evidence_ids"] == ["EV-ACCOUNT", "EV-CYCLE-2026-06"]


def test_closed_claim_supported_when_history_shows_closed():
    acct = {**ACCT, "status_history": ACCT["status_history"] + [
        {"entry_id": "H2", "status": "CLOSED_BY_CONSUMER", "effective_date": "2026-05-20"}]}
    m = _map("I closed this account on 20 May 2026, but you still report it as current.", _ev(acct, CYC))
    assert m["finding"] == "SUPPORTED"


def test_date_opened_claim_compared_with_the_account_record():
    assert _map("I opened this account on 1 Feb 2025, not on 1 Oct 2024.", _ev(ACCT, CYC))["finding"] == "CONTRADICTED"
    assert _map("I opened this account on 1 Oct 2024, not on 1 Feb 2025.", _ev(ACCT, CYC))["finding"] == "SUPPORTED"


def test_dofd_claim_is_never_settled_by_the_reader():
    m = _map("The date of first delinquency you report for this account is wrong.", _ev(ACCT, CYC))
    assert m["finding"] == "NOT_ADDRESSABLE" and "never changed" in m["reason"]


def test_balance_should_be_claim_contradicted_by_the_cycle_record():
    m = _map("My balance on the June statement should be $2,000.00, not $2,500.00.", _ev(ACCT, CYC))
    assert m["finding"] == "CONTRADICTED" and m["evidence_ids"] == ["EV-CYCLE-2026-06"]


def test_payment_after_the_cycle_date_contradicted_and_before_left_to_the_ledger_rule():
    assert _map("I paid $300.00 on 20 Jun 2026, so the balance of $2,500.00 is wrong.",
                _ev(ACCT, CYC))["finding"] == "CONTRADICTED"
    m = _map("I made a payment of $300.00 on 10 Jun 2026 and it is not reflected.", _ev(ACCT, CYC))
    assert m["finding"] == "NOT_ADDRESSABLE" and "ledger" in m["reason"]


def test_balance_claim_without_balance_data_is_not_addressable():
    legacy = {"cycle_date": "2026-06-15", "balance": 2500}
    assert _map("The balance of $2,500 is also too high.", _ev(ACCT, legacy))["finding"] == "NOT_ADDRESSABLE"


def test_payment_timing_claims_keep_the_payment_history_mapping():
    cyc = {**CYC, "dpd_at_cycle": 45}
    m = _map("My June 2026 payment was made on time.", _ev(ACCT, cyc), months=["2026-06"])
    assert m["finding"] == "CONTRADICTED" and m["evidence_ids"] == ["EV-CYCLE-2026-06"]


# ---------------------------------------------------------------- end to end with the unmodified classifier
@pytest.mark.parametrize("builder,scenario,outcome", [
    (synth_status.build_status_cases, "st_verify", "VERIFIED_AS_REPORTED"),
    (synth_status.build_status_cases, "st_status_modify", "MODIFY"),
    (synth_balance.build_balance_cases, "bal_verify", "VERIFIED_AS_REPORTED"),
    (synth_balance.build_balance_cases, "bal_modify_missing_posting", "MODIFY"),
    (multicat.build_multicat_cases, "mc_all_verify", "VERIFIED_AS_REPORTED"),
    (multicat.build_multicat_cases, "mc_ph_bal_modify", "MODIFY"),
])
def test_real_classifier_and_reader_reach_the_gold_outcome(conn, tenant, tmp_path, builder, scenario, outcome):
    b = builder(DEV_SEED, 1, scenarios=[scenario])
    assert b["labels"][0]["gold"]["outcome"] == outcome
    write_sor(tmp_path / "sor.jsonl", b["accounts"], b["acdvs"])
    deps = pipeline.default_deps(MockSystemOfRecord(tmp_path / "sor.jsonl"), OfflineLlmClient(), defaults())
    env = b["acdvs"][0]
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env, tenant_id=tenant),
                                   deps=deps, cfg=defaults(), now=now)
    conn.commit()
    case = repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)
    assert case["categories"] == sorted(b["labels"][0]["categories"])
    assert case["proposed_outcome"] == outcome, case["escalation_reasons"]
