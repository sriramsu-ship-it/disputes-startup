"""Batch 2 wiring (R-07 v2, R-60, R-61) end to end: pipeline, investigation steps, case view (UX-MC.1-4),
export, per-CRA corrections and the R-57 next-cycle check of status and balance fields (AC-60.4), demo pack.
ALL DATA SYNTHETIC (synthgen strata and the committed guided_b2_v1 pack)."""
from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from disputes import corrections as co
from disputes import cycle
from disputes.rules.outcome import RULES_VERSION
from disputes.agents import classify as agent_classify
from disputes.agents.llm import OfflineLlmClient
from disputes.audit.verify import verify_all
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, StubResponseSink, acdv_to_dispute
from disputes.db import repo
from disputes.demo import batch2
from disputes.domain import ArtifactKind, Category, Classification, EscalationReason as E, Route
from disputes.investigation import log as inv
from disputes.web import actions as act
from disputes.web import casedata as cd
from disputes.web import categories_view as cv
from disputes.web import export, views
from disputes.web.views import local_today
from disputes.workflow import pipeline
from synthgen import balance as synth_balance
from synthgen import furnishing, nextcycle
from synthgen import status as synth_status
from test_web_support import A, actor, app_factory, csrf_of, login, seeded  # noqa: F401

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)
Q = f"/ops/t/{A}"
_TODAY = local_today()
FILE_DATE = (_TODAY - timedelta(days=3)).isoformat()
CYCLE = (_TODAY.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


# ---------------------------------------------------------------- helpers
@pytest.fixture
def pack(conn, seeded):
    """G9-G12 seeded through the real pipeline (offline letter reader) into tenant A. {gid: case_id}."""
    out = batch2.seed_batch2(conn, tenant_id=A, now=NOW, cfg=defaults())
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE   # no implicit transaction left open
    conn.commit()
    return out


def _bundle(conn, cid):
    return cd.load_bundle(conn, tenant_id=A, case_id=cid)


def _steps(conn, cid) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for s in inv.steps_for(conn, tenant_id=A, case_id=cid):
        out.setdefault(s["step_type"], []).append(s)
    return out


def _events(conn, cid, etype):
    return [e for e in repo.audit_events_for_case(conn, tenant_id=A, case_id=cid) if e["event_type"] == etype]


def _run_stratum(conn, tmp_path, scenario: str, *, cfg=None, deps_kw=None, tag: str = "", mutate=None):
    """One stratum case through the real pipeline. The classifier's categories are pinned to the stratum's
    dispute codes so these wiring tests do not depend on the offline reader (its own reading of stratum letters
    is tested in test_agents_status_balance_reader.py); the route is agents.classify.route (R-07 v2)."""
    if scenario.startswith("st_"):
        b = synth_status.build_status_cases(20261208, 1, scenarios=[scenario])
        cats = ["ACCOUNT_STATUS"]
        furn = b["furnishing"]
    else:
        b = synth_balance.build_balance_cases(20261208, 1, scenarios=[scenario])
        cats = ["BALANCE"]
        furn = furnishing.build(b["accounts"], b["acdvs"], key="t")
    if mutate:
        mutate(b["acdvs"][0], b["accounts"][0])
    d = tmp_path / (scenario + tag)
    d.mkdir()
    (d / "sor_accounts.jsonl").write_text("".join(json.dumps(a) + "\n" for a in b["accounts"]))
    (d / "sor_furnishing.jsonl").write_text("".join(json.dumps(a) + "\n" for a in furn))
    cfg = cfg or defaults()
    deps = pipeline.default_deps(MockSystemOfRecord(d / "sor_accounts.jsonl"), OfflineLlmClient(), cfg)
    real = deps.classify
    want = frozenset(Category(c) for c in cats)

    def classify(disp, budget):
        c = real(disp, budget)
        return replace(c, categories=want, code_categories=want, llm_categories=want,
                       route=agent_classify.route(want, False, False), escalations=())
    deps.classify = classify
    for k, v in (deps_kw or {}).items():
        setattr(deps, k, v)
    env = b["acdvs"][0]
    env["acdv"]["control_number"] += tag          # a second run of the same ACDV would be a duplicate
    conn.commit()                                 # start idle, so the check below sees the pipeline's own state
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=A, dispute=acdv_to_dispute(env, tenant_id=A), deps=deps,
                                   cfg=cfg, now=now)
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    conn.commit()
    return res, repo.get_case(conn, tenant_id=A, case_id=res.case_id)


def _decision(conn, cid):
    return repo.latest_artifact(conn, tenant_id=A, case_id=cid, kind=ArtifactKind.DECISION)["data"]


# ---------------------------------------------------------------- demo pack (committed fixture, real pipeline)
def test_committed_batch2_fixture_matches_a_fresh_build():
    from synthgen.guided_b2 import build_fixture
    envs, accts, furn = build_fixture()
    for name, rows in (("acdvs.jsonl", envs), ("sor_accounts.jsonl", accts), ("sor_furnishing.jsonl", furn)):
        committed = [json.loads(l) for l in (batch2.FIXTURE_DIR / name).read_text().splitlines() if l.strip()]
        assert committed == json.loads(json.dumps(rows)), name
    for a in accts:   # synthetic identity fields (R-62 support) and status/balance data on the SoR
        assert a["consumer"]["address"]["synthetic"] is True and a["application_channel"]
        assert a["account_number"].startswith("SYNACCT9")
    assert all(e["synthetic"] is True and e["acdv"]["synthetic"] is True for e in envs)


def test_demo_pack_reaches_the_expected_outcomes(conn, pack):
    assert set(pack) == {"G9", "G10", "G11", "G12"}
    g = {k: repo.get_case(conn, tenant_id=A, case_id=v) for k, v in pack.items()}
    assert g["G9"]["state"] == "ESCALATED" and "EVIDENCE_CONFLICT" in g["G9"]["escalation_reasons"]
    assert any(f["rule_id"] == "R-60.DOFD_MISMATCH" for f in _decision(conn, pack["G9"])["firings"])
    assert not _decision(conn, pack["G9"])["corrections"]                       # DOFD is never corrected
    for gid, field in (("G10", "account_status"), ("G11", "current_balance"), ("G12", "current_balance")):
        assert g[gid]["state"] == "DRAFT_READY" and g[gid]["proposed_outcome"] == "MODIFY", gid
        assert {c["field"] for c in _decision(conn, pack[gid])["corrections"]} == {field}, gid
    assert g["G12"]["categories"] == ["ACCOUNT_STATUS", "BALANCE", "PAYMENT_HISTORY"]
    b = _bundle(conn, pack["G12"])
    assert all(m["result"] == "MATCH" for m in b.get(ArtifactKind.COMPARISON))
    assert {c["category"] for c in b.get(ArtifactKind.CATEGORY_CHECKS)["checks"]} == {"ACCOUNT_STATUS", "BALANCE"}
    assert batch2.seed_batch2(conn, tenant_id=A, now=NOW, cfg=defaults()) == {}      # idempotent
    assert verify_all(conn)["ok"]


def test_checks_are_stored_audited_and_logged(conn, pack):
    cid = pack["G9"]
    rows = repo.artifact_history(conn, tenant_id=A, case_id=cid, kind=ArtifactKind.CATEGORY_CHECKS)
    assert len(rows) == 1 and rows[0]["version"] == 1                           # computed once, insert-only
    data = rows[0]["data"]
    assert data["rules_version"] == RULES_VERSION and data["balance_tolerance_cents"] == 0
    assert [c["category"] for c in data["checks"]] == ["ACCOUNT_STATUS"]
    ev = _events(conn, cid, "CATEGORY_CHECKED")
    assert len(ev) == 1 and ev[0]["payload"]["artifact"]["sha256"] == rows[0]["data_sha256"]
    assert ev[0]["payload"]["rule_ids"] == ["R-60"]
    assert any(e["rule_id"] == "R-60.DOFD_MISMATCH" for e in ev[0]["payload"]["escalations"])
    # the classifier routes R-07 v2 itself, so the pipeline guard changes nothing and writes no event
    assert _events(conn, cid, "ROUTE_V2_APPLIED") == []
    assert _events(conn, cid, "CLASSIFIED")[0]["payload"]["route"] == "INVESTIGATE"
    s = _steps(conn, cid)
    assert s["STATUS_HISTORY"][0]["result"] == "FOUND" and s["STATUS_HISTORY"][0]["evidence_ids"] == ["EV-ACCOUNT"]
    assert s["DATES_CHECK"][0]["result"] == "CONFLICT" and "never changed" in s["DATES_CHECK"][0]["detail"]
    assert s["REPORTED_STATUS"][0]["result"] in ("MATCH", "MISMATCH")
    assert "placeholder and is not compared" in s["REPORTED_STATUS"][0]["detail"]
    assert "PAYMENT_PROFILE" not in s                                          # PH is not a category here
    assert "LEDGER_WINDOW" in s and "SOR_ACCOUNT" in s and "FURNISHING_RECORD" in s
    # AC-60.5 / AC-61.5: the ACCOUNT_STATUS and BALANCE checklists are satisfied by the logged steps
    for gid in ("G10", "G11", "G12"):
        assert cd.missing_steps(_bundle(conn, pack[gid])) == [], gid
    g12 = _steps(conn, pack["G12"])
    assert g12["PAYMENT_PROFILE"][0]["result"] == "MATCH"
    assert g12["REPORTED_STATUS"][0]["result"] == "MATCH" and g12["DATES_CHECK"][0]["result"] == "MATCH"
    assert g12["BALANCE_RECON"][0]["result"] == "MISMATCH"
    assert any(i.startswith("EV-CYCLE-") for i in g12["BALANCE_RECON"][0]["evidence_ids"])
    g11 = _steps(conn, pack["G11"])
    assert g11["BALANCE_RECON"][0]["result"] == "MISMATCH" and g11["LEDGER_WINDOW"][0]["result"] == "FOUND"


# ---------------------------------------------------------------- per-category pipeline runs (strata)
def test_status_settled_in_period_escalates_with_rule_shown(conn, seeded, tmp_path):   # AC-60.3 end to end
    res, case = _run_stratum(conn, tmp_path, "st_settled_in_period")
    assert res.state == "ESCALATED" and "EVIDENCE_CONFLICT" in case["escalation_reasons"]
    d = _decision(conn, res.case_id)
    assert any(f["rule_id"] == "R-60.POLICY_EVENT" for f in d["firings"]) and not d["corrections"]
    v = cv.verdict(_bundle(conn, res.case_id))
    assert v["category"] == "ACCOUNT_STATUS" and "R-60.POLICY_EVENT" in v["rule_ids"]
    assert v["text"].startswith("Escalated because account status:")


def test_matches_escalated_chip_names_the_policy_event_and_sorts_after_differs(conn, seeded, tmp_path, app_factory):
    """UX review PR #51: every field matches but a policy event escalates -> amber "Matches · escalated", the
    summary names the event, the section is open, and the export uses the same words on an amber row."""
    res, case = _run_stratum(conn, tmp_path, "st_settled_in_period", tag="MX")
    row = cv.strip(_bundle(conn, res.case_id))["rows"][0]
    assert row["result"] == "ESCALATED" and row["words"] == "Matches · escalated" and row["open"]
    assert row["chip"] == "res-NO_DATA"                                      # amber (atrisk), with the word
    assert row["summary"].startswith("All fields match. Settled on ") and \
        row["summary"].endswith(", inside the disputed period: a supervisor decides.")
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = _html(c, res.case_id)
        x = c.get(f"{Q}/cases/{res.case_id}/export.html").text
    assert 'data-testid="mc-chip">Matches · escalated</span>' in h
    assert re.search(r'<details class="panel mc-cat" id="cat-status"[^>]* open>', h)
    assert re.search(r'<tr class="changed escalated" data-testid="export-compared-row" data-result="ESCALATED">'
                     r'<td>Account status</td><td>All fields match\. Settled on [^<]*</td><td>Matches · escalated', x)


def test_strip_sort_order_differs_escalated_no_record_matches():
    rows = [{"result": r, "category": c} for r, c in (("MATCH", "PAYMENT_HISTORY"), ("NO_DATA", "ACCOUNT_STATUS"),
                                                      ("ESCALATED", "BALANCE"), ("MISMATCH", "PAYMENT_HISTORY"))]
    rows.sort(key=lambda r: (cv.RESULT_ORDER[r["result"]], cv.ORDER.index(r["category"])))
    assert [r["result"] for r in rows] == ["MISMATCH", "ESCALATED", "NO_DATA", "MATCH"]


def _no_month(env, acct):
    env["acdv"]["disputed_months"] = []
    env["acdv"]["attachments"] = []
    env["acdv"]["free_text"] = "CONSUMER DISPUTES CURRENT BALANCE"


def test_ruling1_balance_only_without_a_month_uses_the_latest_cycle_before_receipt(conn, seeded, tmp_path):
    res, case = _run_stratum(conn, tmp_path, "bal_verify", tag="NM", mutate=_no_month)
    assert "MONTHS_UNDETERMINED" not in (case["escalation_reasons"] or [])
    ev = _events(conn, res.case_id, "EVIDENCE_GATHERED")[0]["payload"]
    dm = ev["balance_default_month"]
    assert dm and ev["disputed_months"] == [dm] and ev["balance_default_month_rule"] == "PM ruling 2026-12-08 (1)"
    dispute = _bundle(conn, res.case_id).get(ArtifactKind.DISPUTE)
    cycles = [c for c in json.loads((tmp_path / "bal_verifyNM" / "sor_accounts.jsonl").read_text().splitlines()[0])["cycles"]]
    assert dm == max(c["cycle_month"] for c in cycles if c["cycle_date"] <= dispute["date_received"])
    chk = _bundle(conn, res.case_id).get(ArtifactKind.CATEGORY_CHECKS)
    assert chk["months_defaulted"] is True and chk["checks"][0]["view"]["months_defaulted"] is True
    recon = _steps(conn, res.case_id)["BALANCE_RECON"][0]
    assert recon["detail"].startswith("No disputed month was named: the latest reported cycle on or before the date "
                                      "received") and recon["result"] in ("MATCH", "MISMATCH")


def test_ruling1_without_any_cycle_before_receipt_still_escalates(conn, seeded, tmp_path):
    def mutate(env, acct):
        _no_month(env, acct)
        for c in acct["cycles"]:
            c["cycle_date"] = "2099-01-01"
    res, case = _run_stratum(conn, tmp_path, "bal_verify", tag="NC", mutate=mutate)
    assert res.state == "ESCALATED" and "MONTHS_UNDETERMINED" in case["escalation_reasons"]
    assert "EVIDENCE_MISSING" in case["escalation_reasons"]
    assert _events(conn, res.case_id, "EVIDENCE_GATHERED")[0]["payload"]["balance_default_month"] is None


def test_ruling5_status_date_claims_do_not_widen_months(conn, seeded, tmp_path):
    """PM ruling 2026-12-08 (5): "I opened this account on <date>" maps to DATES_CHECK and does not add that month."""
    res, case = _run_stratum(conn, tmp_path, "st_date_opened_modify", tag="R5")
    env = synth_status.build_status_cases(20261208, 1, scenarios=["st_date_opened_modify"])["acdvs"][0]
    ev = _events(conn, res.case_id, "EVIDENCE_GATHERED")[0]["payload"]
    assert ev["disputed_months"] == sorted(env["acdv"]["disputed_months"])
    assert ev["date_claim_months_not_widened"]                     # the letter's account date was read, not widened
    assert not set(ev["date_claim_months_not_widened"]) & set(ev["disputed_months"])
    assert case["proposed_outcome"] == "MODIFY"
    assert [c["field"] for c in _decision(conn, res.case_id)["corrections"]] == ["date_opened"]
    assert _steps(conn, res.case_id)["DATES_CHECK"][0]["result"] == "MISMATCH"


def test_ruling5_payment_history_claim_months_still_widen():
    from disputes.domain import Claim
    from disputes.rules.evidence import widening_claim_months
    c = lambda t, ty, m: Claim("C1", t, t, "A1", (0, 1), ty, tuple(m))   # noqa: E731
    assert widening_claim_months([c("My March 2026 payment was on time.", "PAYMENT_EVENT", ["2026-03"]),
                                  c("I opened this account in March 2019.", "DATE", ["2019-03"]),
                                  c("I settled it on 2 Sep 2025.", "ACCOUNT_STATUS", ["2025-09"]),
                                  c("The first delinquency date is wrong; I was first late in May 2025.", "DATE",
                                    ["2025-05"])]) == {"2026-03"}


def test_ruling6_payment_claim_lag_config_is_a_placeholder_and_validated():
    from disputes.web import configsvc
    assert defaults().payment_claim_lag_days == 7
    assert configsvc.parse_value("payment_claim_lag_days", "0") == 0
    assert configsvc.parse_value("payment_claim_lag_days", "10") == 10
    with pytest.raises(configsvc.ConfigError):
        configsvc.parse_value("payment_claim_lag_days", "-1")
    with pytest.raises(configsvc.ConfigError):
        configsvc.parse_value("payment_claim_lag_days", "seven")


def test_ruling6_lag_reaches_the_check_and_the_step(conn, seeded, tmp_path):
    res, _ = _run_stratum(conn, tmp_path, "bal_payment_after_cycle", tag="L3",
                          cfg=defaults().with_overrides(payment_claim_lag_days=3))
    chk = _bundle(conn, res.case_id).get(ArtifactKind.CATEGORY_CHECKS)
    assert chk["payment_claim_lag_days"] == 3 and chk["checks"][0]["view"]["payment_lag_days"] == 3
    assert _events(conn, res.case_id, "CATEGORY_CHECKED")[0]["payload"]["payment_claim_lag_days"] == 3
    assert chk["checks"][0]["view"]["claims"]
    assert "within 3 days (placeholder)" in _steps(conn, res.case_id)["BALANCE_RECON"][0]["detail"]


def test_balance_ledger_conflict_escalates_never_modifies(conn, seeded, tmp_path):     # AC-61.3 end to end
    res, case = _run_stratum(conn, tmp_path, "bal_ledger_conflict")
    assert res.state == "ESCALATED" and "EVIDENCE_CONFLICT" in case["escalation_reasons"]
    assert case["proposed_outcome"] == "ESCALATED" and not _decision(conn, res.case_id)["corrections"]
    assert _steps(conn, res.case_id)["BALANCE_RECON"][0]["result"] == "CONFLICT"


def test_balance_tolerance_comes_from_config(conn, seeded, tmp_path):
    res0, c0 = _run_stratum(conn, tmp_path, "bal_off_by_one_cent")
    assert c0["proposed_outcome"] == "MODIFY"
    assert [c["field"] for c in _decision(conn, res0.case_id)["corrections"]] == ["current_balance"]
    res1, c1 = _run_stratum(conn, tmp_path, "bal_off_by_one_cent", tag="T",
                            cfg=defaults().with_overrides(balance_tolerance_cents=1))
    d = _decision(conn, res1.case_id)
    assert d["outcome"] != "MODIFY" and not any(c["field"] == "current_balance" for c in d["corrections"])
    chk = _bundle(conn, res1.case_id).get(ArtifactKind.CATEGORY_CHECKS)
    assert chk["balance_tolerance_cents"] == 1
    assert chk["checks"][0]["view"]["tolerance_note"].startswith("Differences under $0.02")


def test_a_checker_error_fails_safe(conn, seeded, tmp_path):
    def boom(**kw):
        raise RuntimeError("checker failed for SYNACCT")
    res, case = _run_stratum(conn, tmp_path, "st_status_modify", deps_kw={"check_status": boom})
    assert res.state == "ESCALATED" and case["proposed_outcome"] != "MODIFY"
    assert _events(conn, res.case_id, "PIPELINE_ERROR")[0]["payload"]["step"] == "category_checks"
    assert not repo.artifact_history(conn, tenant_id=A, case_id=res.case_id, kind=ArtifactKind.DECISION)


def test_route_v2_lifts_only_investigable_sets():
    def cls(cats, route, esc=(), fraud=()):
        c = frozenset(Category(x) for x in cats)
        return Classification(categories=c, code_categories=c, llm_categories=c, fraud_signal_sources=fraud,
                              llm_confidence=0.9, route=route, escalations=esc)
    out, was = pipeline._route_v2(cls(["PAYMENT_HISTORY", "BALANCE"], Route.ESCALATE_MULTI_ISSUE, (E.MULTI_ISSUE,)))
    assert out.route == Route.INVESTIGATE and out.escalations == () and was == "ESCALATE_MULTI_ISSUE"
    out, was = pipeline._route_v2(cls(["ACCOUNT_STATUS"], Route.OUT_OF_SCOPE))
    assert out.route == Route.INVESTIGATE and was == "OUT_OF_SCOPE"
    for c in (cls(["PAYMENT_HISTORY", "OTHER"], Route.ESCALATE_MULTI_ISSUE, (E.MULTI_ISSUE,)),
              cls(["OTHER"], Route.OUT_OF_SCOPE),
              cls(["BALANCE", "IDENTITY_FRAUD"], Route.ESCALATE_FRAUD, (E.ID_FRAUD_SUSPECTED,)),
              cls(["BALANCE"], Route.ESCALATE_CLASS_CONFLICT, (E.CLASS_CONFLICT,)),
              cls(["BALANCE"], Route.OUT_OF_SCOPE, (), ("keyword",)),
              cls(["BALANCE", "PAYMENT_HISTORY"], Route.ESCALATE_MULTI_ISSUE, (E.MULTI_ISSUE, E.CLASS_CONFLICT))):
        out, was = pipeline._route_v2(c)
        assert out is c and was is None


def test_route_v2_guard_is_a_no_op_on_the_classifiers_own_routes():
    """agents.classify.route applies R-07 v2 itself, so the pipeline guard never changes its output."""
    import itertools
    base = ["PAYMENT_HISTORY", "BALANCE", "ACCOUNT_STATUS", "IDENTITY_FRAUD", "OTHER", "UNCERTAIN"]
    for n in range(0, len(base) + 1):
        for combo in itertools.combinations(base, n):
            for fraud, conflict in itertools.product([False, True], repeat=2):
                cats = frozenset(Category(x) for x in combo)
                r = agent_classify.route(cats, fraud, conflict)
                esc = {Route.ESCALATE_MULTI_ISSUE: (E.MULTI_ISSUE,), Route.ESCALATE_FRAUD: (E.ID_FRAUD_SUSPECTED,),
                       Route.ESCALATE_CLASS_CONFLICT: (E.CLASS_CONFLICT,)}.get(r, ())
                c = Classification(categories=cats, code_categories=cats, llm_categories=cats,
                                   fraud_signal_sources=("keyword",) if fraud else (), llm_confidence=0.9,
                                   route=r, escalations=esc)
                out, was = pipeline._route_v2(c)
                assert out is c and was is None, (combo, fraud, conflict, r)


# ---------------------------------------------------------------- case view (UX-MC.1-4), export, portal
def _html(client, cid):
    r = client.get(f"{Q}/cases/{cid}")
    assert r.status_code == 200, r.text[:500]
    return r.text


def test_case_view_strip_sections_and_verdict(conn, pack, app_factory, seeded):
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h9 = _html(c, pack["G9"])
        h12 = _html(c, pack["G12"])
        h11 = _html(c, pack["G11"])
    # UX-MC.1: one strip row per category, a summary and a chip in words
    assert h9.count('data-testid="mc-row"') == 1 and h12.count('data-testid="mc-row"') == 3
    assert "5 fields compared" in h9 and "Differs, never changed by the system" in h9
    # UX-MC.2: <details> per category, open only with a Differs / No record result, problem categories first
    secs = re.findall(r'<details class="panel mc-cat" id="cat-(\w+)"[^>]*data-category="(\w+)"( open)?>', h12)
    assert [s[1] for s in secs] == ["BALANCE", "PAYMENT_HISTORY", "ACCOUNT_STATUS"]
    assert [bool(s[2]) for s in secs] == [True, False, False]
    assert re.search(r'<details class="panel mc-cat" id="cat-status"[^>]* open>', h9)
    assert 'data-testid="comparison"' in h12 and 'data-testid="status-section"' in h12
    assert 'data-testid="balance-section"' in h12 and 'data-testid="balance-section"' in h11
    # UX-MC.4: the verdict names the deciding category and rule; a MODIFY lists corrected fields by category
    assert re.search(r'data-testid="mc-verdict" data-category="ACCOUNT_STATUS">Escalated because account status: '
                     r'the date of first delinquency differs', h9)
    assert "<code>R-60.DOFD_MISMATCH</code>" in h9
    assert "Modify because balance differs" in h12 and "Payment history and account status match." in h12   # UX 12
    # UX review PR #51 items 1, 2 and 11 on the guided cases
    assert "Date of first delinquency differs in 2 cycles (" in h9 and "A supervisor decides, with counsel." in h9
    assert "Also differs:" not in h9
    assert re.search(r'data-testid="mc-chip">Differs: date of first delinquency \(2 cycles\)</span>', h9)
    assert 'data-testid="case-categories">Balance, payment history and account status</dd>' in h12
    assert 'data-testid="case-categories">Account status</dd>' in h9
    assert "ACCOUNT_STATUS, BALANCE" not in h12
    wc = re.search(r'data-testid="working-corrections">(.*?)</dd>', h12, re.S).group(1)
    assert "Balance" in wc and "current balance: $" in wc and "→ $" in wc
    for h in (h9, h11, h12):          # strict CSP: no style attributes or inline scripts
        assert " style=" not in h and not re.search(r"<script(?![^>]*\bsrc=)", h)
    # the edit form keeps each correction's field (hidden), and no control offers a DOFD change
    assert 'name="corr_field_1" value="current_balance"' in h12
    assert "dofd" not in re.findall(r'name="corr_field_\d+" value="(\w+)"', h9)


def test_strip_is_absent_before_investigation_and_one_row_for_ph(conn, seeded):
    from test_web_support import case
    case(conn, "PH1", "modify")
    b = _bundle(conn, "PH1")
    st = cv.strip(b)
    assert st is not None and [r["category"] for r in st["rows"]] == ["PAYMENT_HISTORY"]
    case(conn, "FR1", "fraud")                    # IDENTITY_FRAUD: never investigated, no strip
    assert cv.strip(_bundle(conn, "FR1")) is None


def test_export_has_status_and_balance_sections_in_words(conn, pack, app_factory, seeded):
    ex9 = export.build_export(conn, tenant_id=A, case_id=pack["G9"])
    assert ex9["status"]["dofd_differs"] is True and ex9["balance"] is None
    assert ex9["category_checks"]["checks"][0]["category"] == "ACCOUNT_STATUS"
    assert ex9["payment_history_investigated"] is False
    ex12 = export.build_export(conn, tenant_id=A, case_id=pack["G12"])
    assert [r["category"] for r in ex12["categories_compared"]] == ["BALANCE", "PAYMENT_HISTORY", "ACCOUNT_STATUS"]
    assert ex12["correction_groups"][0]["name"] == "Balance"
    assert export.build_export(conn, tenant_id=A, case_id=pack["G11"], masked=True)["balance"]
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h9 = c.get(f"{Q}/cases/{pack['G9']}/export.html").text
        h12 = c.get(f"{Q}/cases/{pack['G12']}/export.html").text
    assert 'data-testid="export-status"' in h9 and "Status and dates" in h9
    assert "The date of first delinquency decides" in h9 and 'data-testid="export-ph-not-investigated"' in h9
    assert 'data-testid="export-status"' in h12 and 'data-testid="export-balance"' in h12
    assert 'data-testid="export-compared"' in h12 and 'data-testid="export-verdict"' in h12


def _approve(conn, cid):
    spec = actor("u-spec")
    act.open_case(conn, tenant_id=A, case_id=cid, actor=spec)
    act.approve(conn, tenant_id=A, case_id=cid, actor=spec, sink=StubResponseSink())
    conn.commit()


def _age(conn):
    conn.execute("UPDATE cra_corrections SET effective_cycle = %s, expected_file_date = %s "
                 "WHERE effective_cycle > %s", (CYCLE, FILE_DATE, CYCLE))
    conn.commit()


@pytest.mark.parametrize("gid,field", [("G10", "account_status"), ("G11", "current_balance")])
def test_modify_corrects_every_cra_and_next_cycle_checks_the_field(conn, pack, tmp_path, gid, field):  # AC-60.4
    cid = pack[gid]
    _approve(conn, cid)
    rows = co.for_case(conn, tenant_id=A, case_id=cid)
    acct = repo.get_case(conn, tenant_id=A, case_id=cid)["account_number"]
    furn = MockSystemOfRecord(batch2.FIXTURE_DIR / "sor_accounts.jsonl").get_furnishing(acct)["furnished_to"]
    assert sorted(r["cra"] for r in rows if r["cra"]) == sorted(furn) and len(furn) >= 1
    want = _decision(conn, cid)["corrections"]
    for r in rows:
        assert [(x["field"], x["month"], x["to"]) for x in r["changes"]] == \
               [(w["field"], w["month"], w["corrected"]) for w in want]
    sor = next(r for r in rows if r["channel"] == "SOR_UPDATE_INSTRUCTION")
    assert co.FIELD_LABELS[field] in sor["record"]["what"]
    assert ("$" in sor["record"]["what"]) == (field == "current_balance")
    # the case view and client portal show the corrections in words
    panel = views.corrections_panel(conn, repo.get_case(conn, tenant_id=A, case_id=cid))
    assert all(co.FIELD_LABELS[field] in " ".join(r["what"]) for r in panel["rows"] if r["how"] != co.CHANNEL_LABELS["SOR_UPDATE_INSTRUCTION"])
    _age(conn)
    # clean next-cycle file: the corrected field is carried per field and confirmed for every CRA
    corrs = nextcycle.from_database(conn, tenant_id=A, cycle=CYCLE)
    lines, injected = nextcycle.build(corrs, tenant_id=A, cycle=CYCLE, file_date=FILE_DATE, seed=1, rate=0.0)
    assert not injected and all(field in (l.get("fields") or {}) and not l["payment_history"] for l in lines[1:])
    p = tmp_path / "clean.jsonl"
    nextcycle.write(p, lines)
    s = cycle.check_cycle(conn, tenant_id=A, path=p)
    assert s["compared"] == len(furn) and s["confirmed"] == len(furn) and s["mismatched"] == 0
    # every correction regresses in a later file: one alert per CRA, naming the field and the values in words
    corrs = [dict(k, correction_id=k["correction_id"]) for k in
             conn.execute("SELECT k.correction_id, k.cra, k.outcome, k.changes, k.effective_cycle, c.account_number "
                          "FROM cra_corrections k JOIN cases c ON c.case_id = k.case_id WHERE k.case_id = %s "
                          "AND k.cra IS NOT NULL", (cid,)).fetchall()]
    lines, injected = nextcycle.build(corrs, tenant_id=A, cycle=CYCLE, file_date=FILE_DATE, seed=2, rate=1.0)
    p2 = tmp_path / "regressed.jsonl"
    nextcycle.write(p2, lines)
    conn.execute("UPDATE cra_corrections SET state = 'GENERATED' WHERE case_id = %s AND cra IS NOT NULL", (cid,))
    conn.commit()
    s2 = cycle.check_cycle(conn, tenant_id=A, path=p2)
    assert s2["mismatched"] == len(furn)
    alerts = cycle.open_alerts(conn, tenant_id=A, case_id=cid)
    assert len(alerts) == len(furn) and {a["field"] for a in alerts} == {field}
    t = views.alert_text(alerts[0])
    assert co.FIELD_LABELS[field] in t["head"] and "PH_" not in t["detail"]
    assert verify_all(conn)["ok"]


def test_cycle_compare_reads_the_field_and_normalises_blank():
    corr = {"cra": "SYNTH-CRA-1", "outcome": "MODIFY",
            "changes": [{"field": "date_closed", "month": "2026-05", "from": "2026-04-01", "to": ""}]}
    acct = {"account_number": "SYNACCT1"}
    row = {"cra": "SYNTH-CRA-1", "account_number": "SYNACCT1", "payment_history": {"2026-05": ""}, "fields": {}}
    key = ("SYNTH-CRA-1", "SYNACCT1")
    assert cycle.compare(corr, {key: row}, case=acct)["kind"] == "MISSING"        # never read from payment_history
    assert cycle.compare(corr, {key: {**row, "fields": {"date_closed": {"2026-05": ""}}}}, case=acct) is None
    assert cycle.compare(corr, {key: {**row, "fields": {"date_closed": {"2026-05": None}}}}, case=acct) is None
    d = cycle.compare(corr, {key: {**row, "fields": {"date_closed": {"2026-05": "2026-04-01"}}}}, case=acct)
    assert d["kind"] == "REVERTED" and d["field"] == "date_closed" and d["found"] == "2026-04-01"
    ph = {"cra": "SYNTH-CRA-1", "outcome": "MODIFY", "changes": [{"month": "2026-05", "from": "PH_R30", "to": "PH_R0_CURRENT"}]}
    assert cycle.compare(ph, {key: {**row, "payment_history": {"2026-05": "PH_R0_CURRENT"}}}, case=acct) is None
    # the generator writes blank as "", never null
    lines, _ = nextcycle.build([{"correction_id": "X", **corr, "account_number": "SYNACCT1", "effective_cycle": "2026-06"}],
                               tenant_id=A, cycle="2026-06", file_date="2026-06-05", seed=1, rate=0.0)
    assert lines[1]["fields"] == {"date_closed": {"2026-05": ""}} and lines[1]["payment_history"] == {}


def test_correction_words_by_field():
    assert co.value_words("date_closed", "") == "blank" and co.value_words("date_paid", "2026-08-14") == "14 Aug 2026"
    assert co.value_words("current_balance", "558900") == "$5,589.00"
    assert co.value_words("account_status", "PAID_IN_FULL") == "Paid in full"
    g = cv.correction_groups([{"month": "2026-05", "field": "current_balance", "reported": "100", "corrected": "50"},
                              {"month": "2026-04", "field": "payment_rating", "reported": "PH_R30", "corrected": "PH_R0_CURRENT"},
                              {"month": "2026-04", "field": "date_paid", "reported": None, "corrected": "2026-04-01"}])
    assert [x["name"] for x in g] == ["Payment history", "Account status", "Balance"]
    assert g[0]["lines"] == ["Apr 2026: 30 days late → Current"]
    assert g[1]["lines"] == ["Apr 2026 date paid: blank → 1 Apr 2026"]
    assert g[2]["lines"] == ["May 2026 current balance: $1.00 → $0.50"]


# ---------------------------------------------------------------- config, edit form, evidence, furnishing
def test_balance_tolerance_config_accepts_zero_refuses_negative():
    from disputes.web import configsvc
    assert defaults().balance_tolerance_cents == 0
    assert configsvc.parse_value("balance_tolerance_cents", "0") == 0
    assert configsvc.parse_value("balance_tolerance_cents", "49") == 49
    with pytest.raises(configsvc.ConfigError):
        configsvc.parse_value("balance_tolerance_cents", "-1")
    with pytest.raises(configsvc.ConfigError):
        configsvc.parse_value("repeat_window_days", "0")


def test_edit_keeps_the_correction_field_and_refuses_dofd():
    from disputes.web.app import _corrections
    form = {"corr_month_1": "2026-05", "corr_field_1": "date_closed", "corr_reported_1": "2026-04-01",
            "corr_corrected_1": "", "corr_month_2": "", "corr_corrected_2": ""}
    got = _corrections(form)
    assert got == [{"month": "2026-05", "field": "date_closed", "reported": "2026-04-01", "corrected": ""}]
    assert act._clean_corrections(got)[0]["corrected"] == ""                        # a date may become blank
    with pytest.raises(act.ActionError):
        act._clean_corrections([{"month": "2026-05", "field": "dofd", "corrected": "2026-01-01"}])
    with pytest.raises(act.ActionError):
        act._clean_corrections([{"month": "2026-05", "field": "current_balance", "corrected": ""}])


def test_ev_account_never_carries_the_consumer_address(tmp_path):
    from disputes.rules.evidence import gather_evidence
    b = synth_status.build_status_cases(20261208, 1, scenarios=["st_verify"])
    assert b["accounts"][0]["consumer"]["address"]
    (tmp_path / "sor_accounts.jsonl").write_text(json.dumps(b["accounts"][0]) + "\n")
    d = acdv_to_dispute(b["acdvs"][0])
    ev = gather_evidence(d, MockSystemOfRecord(tmp_path / "sor_accounts.jsonl"), list(d.disputed_months), NOW)
    acct = next(e for e in ev if e.evidence_id == "EV-ACCOUNT").content
    assert "address" not in acct["consumer"] and "ssn" not in acct["consumer"] and "dob" not in acct["consumer"]
    assert acct["status_history"]                                             # status data still reaches R-60


def test_furnishing_build_carries_status_and_dates_per_cycle():
    b = synth_status.build_status_cases(20261208, 1, scenarios=["st_status_modify"])
    rec = furnishing.build(b["accounts"], b["acdvs"], key="t")[0]
    last = rec["cycles"][-1]
    assert last["account_status"] != furnishing.STATUS_PLACEHOLDER
    assert {"date_opened", "date_closed", "dofd", "date_paid", "compliance_condition_code"} <= set(last)
    plain = synth_balance.build_balance_cases(20261208, 1, scenarios=["bal_verify"])
    assert furnishing.build(plain["accounts"], plain["acdvs"], key="t")[0]["cycles"][-1]["account_status"] \
        == furnishing.STATUS_PLACEHOLDER                                         # no status data: unchanged


def test_client_portal_case_shows_balance_corrections_in_words(conn, pack, app_factory, seeded):
    _approve(conn, pack["G11"])
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-client-a")
        r = c.get(f"/client/cases/{pack['G11']}")
        x = c.get(f"/client/cases/{pack['G11']}/export.html")
    assert r.status_code == 200 and "current balance: $" in r.text and "265982" not in r.text
    assert x.status_code == 200 and 'data-testid="export-balance"' in x.text
    assert " style=" not in r.text


def test_f2_f3_policy_event_reason_in_plain_words(conn, seeded, tmp_path, app_factory):
    """UX review PR #51 F2/F3: on a matches-escalated case the Decision panel names the policy event instead of
    "Our records disagree", and the escalation list shows "Policy event" / "Settled <d Mon yyyy>" instead of the raw
    EVIDENCE_CONFLICT chip and "SETTLED yyyy-mm-dd"; the code stays in the title attribute and the rule ID is shown."""
    res, case = _run_stratum(conn, tmp_path, "st_settled_in_period", tag="F23")
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = _html(c, res.case_id)
    panel = h[h.index('data-testid="escalated-panel"'):]
    panel = panel[:panel.index("</div>")]
    m = re.search(r"<strong>A policy event needs a supervisor: settled (\d{1,2} [A-Z][a-z]{2} \d{4}), "
                  r"inside the disputed period</strong>\.", panel)
    assert m and "Our records disagree" not in panel and "SETTLED" not in panel
    esc = h[h.index('data-testid="escalations"'):]
    esc = esc[:esc.index("</ul>")]
    assert 'title="EVIDENCE_CONFLICT" data-testid="escalation-chip">Policy event</span>' in esc
    assert f'<strong data-testid="escalation-words">Settled {m.group(1)}</strong>' in esc
    assert "R-60.POLICY_EVENT" in esc and not re.search(r"SETTLED \d{4}-\d{2}-\d{2}", esc)
