"""G-b1 (PM ruling 2026-12-08, roadmap §4b): a payment-history month named only in the letter widens the
comparison window (R-08: disputed months = ACDV ∪ claim months, plus letter-named payment months); a widened
month with no SoR data compares NO_DATA -> EVIDENCE_MISSING. ALL DATA SYNTHETIC (synthgen v0 cases)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from test_agents_helpers import write_sor
from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import Attachment, Dispute, MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.rules.evidence import letter_months
from disputes.workflow import pipeline
from synthgen import generator


def _dispute(*texts: str) -> Dispute:
    atts = tuple(Attachment(f"A{i}", "letter.txt", "text/plain", 1, t, "0" * 64)
                 for i, t in enumerate(texts, start=1))
    return Dispute(tenant_id="t", channel="ACDV", source_schema_version="x", raw_payload_sha256="0" * 64,
                   synthetic=True, control_number="CN", cra="SYNTH-CRA-1", date_received=None,
                   response_due_date=None, account_number="SYNACCT0", consumer_name="Test Person",
                   dispute_codes=("PLH-PH-01",), disputed_months=("2026-03",),
                   free_text="CONSUMER DISPUTES PAYMENT HISTORY JUN 2026", attachments=atts)


# ---------------------------------------------------------------- letter_months (pure)
def test_letter_months_finds_a_payment_month_named_only_in_the_letter():
    d = _dispute("Dear Sir,\nMy March 2026 payment was on time.\n"
                 "Please also fix 02/2026, which was never 30 days late.\nThank you.")
    assert letter_months(d) == ["2026-02", "2026-03"]


def test_letter_months_ignores_dates_lines_account_dates_balances_and_free_text():
    d = _dispute("2026-10-22\nOct 22, 2026\n"
                 "I closed this account in April 2026 and you still show it open.\n"
                 "My balance in May 2026 is wrong; I paid it off in May 2026.\n"
                 "The account was opened in January 2019.\n"
                 "Statement period: 2026-07-01 to 2026-07-28")
    assert letter_months(d) == []          # the free text's JUN 2026 is not the letter either


# ---------------------------------------------------------------- end to end (real pipeline, offline reader)
def _case(conn, tenant, tmp_path, extra_sentence: str, *, mutate=None, seed: int = 20261208, idx: int = 3):
    d = generator.build_case(seed, idx, "ph_verify")
    m = d.acdv["disputed_months"][0]
    prev = generator.month_add(m, -1)
    if mutate:
        mutate(d.account, prev)
    sent = extra_sentence.format(prev=f"{prev[5:]}/{prev[:4]}")
    d.letter_sentences = d.letter_sentences[:-2] + [(sent, None)] + d.letter_sentences[-2:]
    d.expected = None
    env, acct, _ = generator.finish(d, seed, set())
    write_sor(tmp_path / "sor.jsonl", [acct], [env])
    deps = pipeline.default_deps(MockSystemOfRecord(tmp_path / "sor.jsonl"), OfflineLlmClient(), defaults())
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env, tenant_id=tenant),
                                   deps=deps, cfg=defaults(), now=now)
    conn.commit()
    case = repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)
    ev = [e for e in repo.audit_events_for_case(conn, tenant_id=tenant, case_id=res.case_id)
          if e["event_type"] == "EVIDENCE_GATHERED"]
    return m, prev, acct, case, ev


def _wrongly_late(acct, month):
    c = next(c for c in acct["cycles"] if c["cycle_month"] == month)
    c["dpd_at_cycle"], c["reported_rating"] = 0, "PH_R30"


def test_a_letter_only_month_is_compared_and_a_wrong_rating_there_blocks_verify(conn, tenant, tmp_path):
    # the SoR reports the earlier month late although DPD is 0; the letter names that month only in a
    # "Please ..." sentence, which the offline reader does not extract as a claim (the B2 miss G-b1 fixes)
    m, prev, acct, case, ev = _case(conn, tenant, tmp_path, "Please also fix {prev}, which was never 30 days late.",
                                    mutate=_wrongly_late)
    p = ev[0]["payload"]
    assert p["letter_only_months"] == [prev] and p["letter_months_rule_id"] == "G-b1"
    assert {m, prev} <= set(p["disputed_months"])
    assert case["proposed_outcome"] == "MODIFY" and case["state"] == "DRAFT_READY"


def test_without_the_letter_month_the_same_case_would_verify(conn, tenant, tmp_path):
    """Control for the test above: the extra sentence names no month, so only the ACDV month is compared."""
    m, prev, acct, case, ev = _case(conn, tenant, tmp_path, "Please also check the other months.",
                                    mutate=_wrongly_late)
    assert ev[0]["payload"]["letter_only_months"] == []
    assert prev not in ev[0]["payload"]["disputed_months"]


def test_a_letter_only_month_with_no_sor_data_escalates_evidence_missing(conn, tenant, tmp_path):
    m, prev, acct, case, ev = _case(conn, tenant, tmp_path, "Please also fix 01/2019, which was never 30 days late.")
    assert "2019-01" not in {c["cycle_month"] for c in acct["cycles"]}
    assert ev[0]["payload"]["letter_only_months"] == ["2019-01"]
    assert case["state"] == "ESCALATED" and "EVIDENCE_MISSING" in case["escalation_reasons"]
