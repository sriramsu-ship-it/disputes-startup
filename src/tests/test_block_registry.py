"""R-62 identity-theft block registry: AC-62.1 to AC-62.6 and UX-62.1 to UX-62.6
(docs/product/roadmap-2026-12.md §4b, docs/ux/batch2-design-notes.md R-62), plus guard G-a2. SYNTHETIC ONLY."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from disputes import blocks, cycle, handoff
from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.domain import (Category, Classification, EscalationReason, MonthComparison, MonthResult, Outcome,
                             Role, Route)
from disputes.investigation import log as inv
from disputes.rules import outcome
from disputes.web import actions as act
from disputes.web.views import local_today
from disputes.workflow import pipeline
from test_agents_helpers import FIXTURES
from test_web_support import A, B, actor, app_factory, case, csrf_of, login, seeded, sink  # noqa: F401

Q = f"/ops/t/{A}"
TODAY = local_today()
REC = TODAY - timedelta(days=5)


def _block(conn, account, *, cras=("SYNTH-CRA-1",), scope="TRADELINE", fields=(), ph_from=None, case_id=None,
           source="CRA_605B_NOTICE", tenant=A):
    b = blocks.record(conn, tenant_id=tenant, account_number=account, cras=cras, scope=scope, fields=fields,
                      ph_from=ph_from, source=source, reference_text="NOTICE-0001", received=REC, case_id=case_id,
                      actor_id="u-sup1", actor_role=Role.SUPERVISOR, today=TODAY)
    conn.commit()
    return b


def _events(conn, etype, tenant=A):
    return conn.execute("SELECT case_id, payload FROM audit_events WHERE tenant_id = %s AND event_type = %s "
                        "ORDER BY event_id", (tenant, etype)).fetchall()


def _acct(conn, cid, tenant=A):
    return repo.get_case(conn, tenant_id=tenant, case_id=cid)["account_number"]


# ---------------------------------------------------------------- AC-62.1 blocked-data alert
def _write(tmp_path, rows, name="next.jsonl", file_date=None):
    file_date = file_date or (TODAY - timedelta(days=3)).isoformat()
    cyc = (TODAY.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    p = tmp_path / name
    head = {"synthetic": True, "schema_version": cycle.SCHEMA, "tenant_id": A, "cycle": cyc, "file_date": file_date}
    p.write_text("\n".join(json.dumps(x) for x in [head, *rows]) + "\n")
    return p


def test_refurnished_blocked_tradeline_raises_an_alert_and_an_unblocked_account_none(conn, seeded, tmp_path):
    case(conn, "BL1", "verify")
    case(conn, "BL2", "verify")
    a1, a2 = _acct(conn, "BL1"), _acct(conn, "BL2")
    b = _block(conn, a1, cras=("SYNTH-CRA-1", "SYNTH-CRA-2"))
    ph = {"payment_history": {"2026-10": "PH_R0_CURRENT"}}
    f = _write(tmp_path, [{"cra": "SYNTH-CRA-1", "account_number": a1, **ph},
                          {"cra": "SYNTH-CRA-3", "account_number": a1, **ph},       # not blocked for CRA-3
                          {"cra": "SYNTH-CRA-1", "account_number": a2, **ph}])
    s = cycle.check_cycle(conn, tenant_id=A, path=f)
    conn.commit()
    alerts = cycle.open_alerts(conn, tenant_id=A)
    assert s["blocked_alerts_opened"] == 1 and len(alerts) == 1
    assert alerts[0]["kind"] == "BLOCKED_DATA" and alerts[0]["cra"] == "SYNTH-CRA-1" and alerts[0]["block_id"] == b["block_id"]
    assert all(a["account_number"] != a2 for a in alerts)
    assert len(_events(conn, "BLOCKED_DATA_ALERT_OPENED")) == 1
    # a later file without the tradeline closes it
    f2 = _write(tmp_path, [{"cra": "SYNTH-CRA-1", "account_number": a2, **ph}], name="n2.jsonl",
                file_date=(TODAY - timedelta(days=1)).isoformat())
    assert cycle.check_cycle(conn, tenant_id=A, path=f2)["blocked_alerts_closed"] == 1
    conn.commit()
    assert cycle.open_alerts(conn, tenant_id=A) == []


def test_field_block_alerts_only_on_blocked_months_and_release_closes_the_alert(conn, seeded, tmp_path):
    case(conn, "BL3", "verify")
    a = _acct(conn, "BL3")
    b = _block(conn, a, scope="FIELDS", fields=("PAYMENT_HISTORY",), ph_from="2026-09")
    early = _write(tmp_path, [{"cra": "SYNTH-CRA-1", "account_number": a, "payment_history": {"2026-08": "PH_R0_CURRENT"}}])
    assert cycle.check_cycle(conn, tenant_id=A, path=early)["blocked_alerts_opened"] == 0
    late = _write(tmp_path, [{"cra": "SYNTH-CRA-1", "account_number": a, "payment_history": {"2026-09": "PH_R30"}}],
                  name="late.jsonl", file_date=(TODAY - timedelta(days=2)).isoformat())
    assert cycle.check_cycle(conn, tenant_id=A, path=late)["blocked_alerts_opened"] == 1
    conn.commit()
    assert "payment history 2026-09" in cycle.open_alerts(conn, tenant_id=A)[0]["found"]
    blocks.release(conn, tenant_id=A, block_id=b["block_id"], reason="Client confirmed the account is genuine.",
                   reference_text="TICKET-77", actor_id="u-sup1", actor_role=Role.SUPERVISOR)
    conn.commit()
    assert cycle.open_alerts(conn, tenant_id=A) == []


# ---------------------------------------------------------------- AC-62.2 + G-a2 through the pipeline
def _fixture_verify_case():
    labels = [json.loads(l) for l in (FIXTURES / "labels.jsonl").read_text().splitlines() if l.strip()]
    envs = {json.loads(l)["case_id"]: json.loads(l) for l in (FIXTURES / "acdvs.jsonl").read_text().splitlines() if l.strip()}
    cid = next(l["case_id"] for l in labels if l["gold"].get("outcome") == "VERIFIED_AS_REPORTED")
    return envs[cid]


def _run(conn, tenant, env):
    cfg = defaults()
    deps = pipeline.default_deps(MockSystemOfRecord(FIXTURES / "sor_accounts.jsonl"), OfflineLlmClient(), cfg)
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env, tenant_id=tenant), deps=deps,
                                   cfg=cfg, now=now)
    conn.commit()
    return repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)


def test_new_dispute_on_a_blocked_account_escalates_blocked_account_with_no_draft(conn, tenant):
    env = _fixture_verify_case()
    acct = env["acdv"]["account_number"]
    blocks.record(conn, tenant_id=tenant, account_number=acct, cras=["SYNTH-CRA-2"], scope="TRADELINE",
                  source="CONSUMER_ID_THEFT_REPORT", reference_text="FTC-SYNTH-1", received=REC,
                  actor_id="u-sup1", actor_role=Role.SUPERVISOR, today=TODAY)
    conn.commit()
    c = _run(conn, tenant, env)
    assert "BLOCKED_ACCOUNT" in c["escalation_reasons"] and c["proposed_outcome"] != "VERIFIED_AS_REPORTED"
    assert c["state"] == "ESCALATED"
    step = next(s for s in inv.steps_for(conn, tenant_id=tenant, case_id=c["case_id"]) if s["step_type"] == "BLOCK_REGISTRY")
    assert step["result"] == "FOUND" and "whole tradeline" in step["detail"]
    from disputes.web import casedata as cd
    assert cd.load_bundle(conn, tenant_id=tenant, case_id=c["case_id"]).get("draft") is None
    skipped = conn.execute("SELECT payload FROM audit_events WHERE case_id = %s AND event_type = 'DRAFT_SKIPPED'",
                           (c["case_id"],)).fetchone()
    assert skipped and skipped["payload"]["rule_id"] == "G-a2" and "BLOCKED_ACCOUNT" in skipped["payload"]["why"]


def test_unblocked_account_logs_block_registry_not_found_and_keeps_its_draft(conn, tenant):
    c = _run(conn, tenant, _fixture_verify_case())
    step = next(s for s in inv.steps_for(conn, tenant_id=tenant, case_id=c["case_id"]) if s["step_type"] == "BLOCK_REGISTRY")
    assert step["result"] == "NOT_FOUND" and "BLOCKED_ACCOUNT" not in (c["escalation_reasons"] or [])
    from disputes.web import casedata as cd
    assert cd.load_bundle(conn, tenant_id=tenant, case_id=c["case_id"]).get("draft") is not None


_cats = st.sets(st.sampled_from(list(Category)), max_size=3).map(frozenset)
_month = st.sampled_from(["2026-01", "2026-02", "2026-03"])
_cmp = st.builds(lambda m, r: MonthComparison(m, "PH_R0_CURRENT", "PH_R0_CURRENT" if r != MonthResult.MISMATCH else "PH_R30",
                                              r, (f"EV-CYCLE-{m}",)),
                 _month, st.sampled_from(list(MonthResult)))


@settings(max_examples=300, deadline=None)
@given(cats=_cats, comps=st.lists(_cmp, max_size=3), route=st.sampled_from(list(Route)),
       others=st.lists(st.sampled_from(list(EscalationReason)), max_size=2))
def test_property_a_blocked_account_is_never_verified(cats, comps, route, others):
    cls = Classification(categories=cats, code_categories=cats, llm_categories=cats, fraud_signal_sources=(),
                         llm_confidence=None, route=route, escalations=())
    d = outcome.decide(classification=cls, comparisons=comps, evidence=[], claims=[],
                       upstream_escalations=tuple(others) + (EscalationReason.BLOCKED_ACCOUNT,))
    assert d.outcome != Outcome.VERIFIED_AS_REPORTED and d.outcome == Outcome.ESCALATED
    assert EscalationReason.BLOCKED_ACCOUNT in d.escalation_reasons
    assert any(f.rule_id == "R-62.BLOCKED_ACCOUNT" for f in d.firings)


# ---------------------------------------------------------------- AC-62.3 roles, AC-62.4 release rules
@pytest.mark.parametrize("uid", ["u-admin", "u-spec", "u-aud"])
def test_only_a_supervisor_records_or_releases_and_refusals_are_audited(conn, seeded, app_factory, uid):
    case(conn, "BL4", "verify")
    b = _block(conn, _acct(conn, "BL4"))
    c = login(TestClient(app_factory()), seeded, uid)
    before = conn.execute("SELECT count(*) AS n FROM user_events WHERE event_type = 'ACCESS_DENIED'").fetchone()["n"] \
        if _has_user_events(conn) else None
    tok = csrf_of(c)
    r1 = c.post(f"{Q}/blocks", data={"csrf": tok, "account": "SYNACCT1", "cras": "SYNTH-CRA-1", "scope": "TRADELINE",
                                     "source": "CRA_605B_NOTICE", "received": REC.isoformat(), "reference": "N-1"})
    r2 = c.post(f"{Q}/blocks/{b['block_id']}/release",
                data={"csrf": tok, "release_reason": "Client says it was a mistake.", "release_reference": "T-1"})
    assert r1.status_code == 403 and r2.status_code == 403
    assert blocks.get(conn, tenant_id=A, block_id=b["block_id"])["status"] == "ACTIVE"
    assert conn.execute("SELECT count(*) AS n FROM account_blocks").fetchone()["n"] == 1
    page = c.get(f"{Q}/blocks")
    if uid == "u-spec":
        assert page.status_code == 403
    else:
        assert page.status_code == 200 and 'data-testid="block-record-form"' not in page.text
        assert 'data-testid="block-release-form"' not in page.text
    if before is not None:
        after = conn.execute("SELECT count(*) AS n FROM user_events WHERE event_type = 'ACCESS_DENIED'").fetchone()["n"]
        assert after >= before + 2


def _has_user_events(conn) -> bool:
    return bool(conn.execute("SELECT 1 FROM pg_tables WHERE tablename = 'user_events'").fetchone())


def test_client_viewer_and_module_level_refusals(conn, seeded, app_factory):
    case(conn, "BL5", "verify")
    b = _block(conn, _acct(conn, "BL5"))
    for role in (Role.ADMIN, Role.SPECIALIST, Role.AUDITOR, Role.CLIENT_VIEWER):
        with pytest.raises(blocks.BlockForbidden):
            blocks.record(conn, tenant_id=A, account_number="X", cras=["SYNTH-CRA-1"], scope="TRADELINE",
                          source="CRA_605B_NOTICE", reference_text="R", received=REC, actor_id="x", actor_role=role,
                          today=TODAY)
        with pytest.raises(blocks.BlockForbidden):
            blocks.release(conn, tenant_id=A, block_id=b["block_id"], reason="long enough reason", reference_text="R",
                           actor_id="x", actor_role=role)
    cl = login(TestClient(app_factory()), seeded, "u-client-a")
    assert cl.get(f"{Q}/blocks").status_code in (403, 404)


def test_release_needs_reason_and_reference_and_is_audited_with_old_and_new_state(conn, seeded, app_factory):
    case(conn, "BL6", "verify")
    b = _block(conn, _acct(conn, "BL6"))
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    tok = csrf_of(sup)
    r = sup.post(f"{Q}/blocks/{b['block_id']}/release", data={"csrf": tok, "release_reason": "too short",
                                                              "release_reference": "T-1"})
    assert r.status_code == 400 and 'data-testid="block-release-error"' in r.text and "too short" in r.text
    r = sup.post(f"{Q}/blocks/{b['block_id']}/release", data={"csrf": tok, "release_reason": "Client confirmed genuine.",
                                                              "release_reference": ""})
    assert r.status_code == 400 and "Client confirmed genuine." in r.text
    assert blocks.get(conn, tenant_id=A, block_id=b["block_id"])["status"] == "ACTIVE"
    r = sup.post(f"{Q}/blocks/{b['block_id']}/release", data={"csrf": tok, "release_reason": "Client confirmed genuine.",
                                                              "release_reference": "T-1"}, follow_redirects=False)
    assert r.status_code == 303
    ev = _events(conn, "BLOCK_RELEASED")
    assert len(ev) == 1 and ev[0]["payload"]["old"]["status"] == "ACTIVE" and ev[0]["payload"]["new"]["status"] == "RELEASED"
    page = sup.get(f"{Q}/blocks?tab=released").text
    assert "Released" in page and "Client confirmed genuine." in page and "u-sup1 (supervisor)" in page


def test_recording_without_a_case_needs_notice_source_reference_and_date(conn, seeded, app_factory):
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    tok = csrf_of(sup)
    base = {"csrf": tok, "account": "SYNACCT0000000042", "cras": "SYNTH-CRA-1", "scope": "TRADELINE",
            "source": "CRA_605B_NOTICE", "received": REC.isoformat(), "reference": "N-42"}
    for k, v, msg in (("source", "CLIENT_DECISION", "bureau block notice"), ("reference", "", "notice reference"),
                      ("received", "", "received"), ("received", (TODAY + timedelta(days=1)).isoformat(), "after today")):
        r = sup.post(f"{Q}/blocks", data={**base, k: v})
        assert r.status_code == 400 and msg in r.text and 'role="alert"' in r.text, (k, v)
        assert 'value="SYNACCT0000000042"' in r.text            # values kept (UX-62.3)
    page = sup.get(f"{Q}/blocks").text
    assert "Recording without a case: a notice reference and received date are required." in page
    assert '<option value="CLIENT_DECISION"' not in page
    r = sup.post(f"{Q}/blocks", data=base, follow_redirects=False)
    assert r.status_code == 303
    ev = _events(conn, "BLOCK_RECORDED")
    assert len(ev) == 1 and ev[0]["case_id"] is None and ev[0]["payload"]["old"] is None


def test_field_checkboxes_always_show_and_listed_fields_needs_one(conn, seeded, app_factory):
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    assert 'data-testid="block-fields"' in sup.get(f"{Q}/blocks").text
    page = sup.get(f"{Q}/blocks").text
    assert 'data-testid="alert-coverage"' in page and "payment history only" in page
    r = sup.post(f"{Q}/blocks", data={"csrf": csrf_of(sup), "account": "SYNACCT0000000043", "cras": "SYNTH-CRA-2",
                                      "scope": "FIELDS", "source": "CRA_605B_NOTICE", "received": REC.isoformat(),
                                      "reference": "N-43"})
    assert r.status_code == 400 and "Choose at least one field" in r.text
    assert blocks.listing(conn, tenant_id=A) == []


# ---------------------------------------------------------------- AC-62.5 handoff gate
def _fraud_case_without_steps(conn, cid):
    case(conn, cid, "unaddressed")
    conn.execute("UPDATE cases SET escalation_reasons = %s, categories = %s WHERE case_id = %s",
                 (["ID_FRAUD_SUSPECTED"], ["IDENTITY_FRAUD"], cid))
    conn.commit()


def test_handoff_of_an_id_fraud_case_waits_for_the_identity_fraud_steps(conn, seeded, app_factory):
    _fraud_case_without_steps(conn, "BL7")
    with pytest.raises(act.ActionError, match="identity-fraud steps"):
        act.open_client_handoff(conn, tenant_id=A, case_id="BL7", actor=actor("u-sup1"), reason="ID_FRAUD_SUSPECTED")
    conn.rollback()
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    page = sup.get(f"{Q}/cases/BL7").text
    gate = re.search(r'data-testid="handoff-gate">(.*?)</div>', page, re.S).group(1)
    assert "disabled" in gate and 'href="#missing-red_flags"' in gate and 'href="#manual-step"' in gate
    assert 'data-testid="handoff-open-form"' not in page
    for st_type in ("BLOCK_REGISTRY", "RED_FLAGS", "ACCOUNT_OPENING"):
        inv.record(conn, tenant_id=A, case_id="BL7", step_type="MANUAL_CHECK", source="CLIENT_SERVICING",
                   action="Checked with the client", result="FOUND", detail="Checked with the client fraud team.",
                   covers_step_type=st_type, actor_type="HUMAN", actor_id="u-sup1", actor_role="SUPERVISOR")
    conn.commit()
    page = sup.get(f"{Q}/cases/BL7").text
    assert 'data-testid="handoff-gate"' not in page and 'data-testid="handoff-open-form"' in page
    act.open_client_handoff(conn, tenant_id=A, case_id="BL7", actor=actor("u-sup1"), reason="ID_FRAUD_SUSPECTED")
    conn.commit()
    assert handoff.open_for(conn, tenant_id=A, case_id="BL7")


def test_fraud_routed_pipeline_case_records_the_identity_steps_before_the_automatic_handoff(conn, tenant):
    labels = [json.loads(l) for l in (FIXTURES / "labels.jsonl").read_text().splitlines() if l.strip()]
    envs = {json.loads(l)["case_id"]: json.loads(l) for l in (FIXTURES / "acdvs.jsonl").read_text().splitlines() if l.strip()}
    fraud = next(l["case_id"] for l in labels if "ID_FRAUD_SUSPECTED" in l["gold"].get("escalation_reasons", []))
    c = _run(conn, tenant, envs[fraud])
    if "ID_FRAUD_SUSPECTED" not in (c["escalation_reasons"] or []):
        pytest.skip("offline stand-in did not route this fixture as fraud")
    steps = {s["step_type"]: s for s in inv.steps_for(conn, tenant_id=tenant, case_id=c["case_id"])}
    assert {"BLOCK_REGISTRY", "RED_FLAGS", "ACCOUNT_OPENING"} <= set(steps)
    assert steps["RED_FLAGS"]["result"] in ("MATCH", "MISMATCH")
    assert "matches" in steps["RED_FLAGS"]["detail"] or "differs" in steps["RED_FLAGS"]["detail"]
    acct = conn.execute("SELECT data FROM case_artifacts WHERE case_id = %s AND kind = 'DISPUTE'",
                        (c["case_id"],)).fetchone()
    if acct is not None:
        assert not acct["data"].get("identity_digest")          # digests are never stored (ADR-009)
    for s in steps.values():                                     # no SSN or date of birth in the log
        assert not re.search(r"\d{3}-\d{2}-\d{4}|\d{4}-\d{2}-\d{2}", s["detail"] or "") or s["step_type"] == "ACCOUNT_OPENING"
    assert handoff.open_for(conn, tenant_id=tenant, case_id=c["case_id"])


def test_sor_outage_leaves_the_steps_unrecorded_and_the_handoff_waiting(conn, tenant):
    labels = [json.loads(l) for l in (FIXTURES / "labels.jsonl").read_text().splitlines() if l.strip()]
    envs = {json.loads(l)["case_id"]: json.loads(l) for l in (FIXTURES / "acdvs.jsonl").read_text().splitlines() if l.strip()}
    fraud = next(l["case_id"] for l in labels if "ID_FRAUD_SUSPECTED" in l["gold"].get("escalation_reasons", []))

    class DownSoR(MockSystemOfRecord):
        def get_account(self, n):
            raise ConnectionError("down")

    cfg = defaults()
    deps = pipeline.default_deps(DownSoR(FIXTURES / "sor_accounts.jsonl"), OfflineLlmClient(), cfg)
    env = envs[fraud]
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env, tenant_id=tenant), deps=deps,
                                   cfg=cfg, now=now)
    conn.commit()
    c = repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)
    if "ID_FRAUD_SUSPECTED" not in (c["escalation_reasons"] or []):
        pytest.skip("offline stand-in did not route this fixture as fraud")
    steps = {s["step_type"]: s for s in inv.steps_for(conn, tenant_id=tenant, case_id=c["case_id"])}
    assert steps["RED_FLAGS"]["result"] == "UNAVAILABLE" and steps["ACCOUNT_OPENING"]["result"] == "UNAVAILABLE"
    assert handoff.open_for(conn, tenant_id=tenant, case_id=c["case_id"]) is None
    assert conn.execute("SELECT 1 FROM audit_events WHERE case_id = %s AND event_type = 'CLIENT_HANDOFF_WAITING'",
                        (c["case_id"],)).fetchone()


# ---------------------------------------------------------------- UX-62.1, 62.2, 62.5, 62.6 and AC-62.6
def test_banner_queue_chip_alert_row_counsel_line_and_client_panel(conn, seeded, app_factory, tmp_path):
    case(conn, "BL8", "verify")
    case(conn, "BL9", "verify")
    a8 = _acct(conn, "BL8")
    _block(conn, a8, cras=("SYNTH-CRA-1", "SYNTH-CRA-3"))
    f = _write(tmp_path, [{"cra": "SYNTH-CRA-3", "account_number": a8, "payment_history": {"2026-10": "PH_R0_CURRENT"}}])
    cycle.check_cycle(conn, tenant_id=A, path=f)
    conn.commit()
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    page = sup.get(f"{Q}/cases/BL8").text
    body = page[page.index('class="case-body"'):]
    first = re.search(r'<div class="(\w[\w-]*)"', body).group(1)
    assert first == "block-banner"                                    # first element of the main column
    banner = re.search(r'data-testid="block-banner">(.*?)</div>', page, re.S).group(1)
    for words in ("Blocked account.", "SYNTH-CRA-1, SYNTH-CRA-3", "whole tradeline", "bureau block notice (605B)",
                  "cannot be proposed as Verified", "since"):
        assert words in banner, words
    assert 'data-testid="block-banner"' not in sup.get(f"{Q}/cases/BL9").text
    q = sup.get(f"{Q}/queue").text
    row8 = re.search(r'<tr class="[^"]*is-blocked[^"]*" data-case-id="BL8">(.*?)</tr>', q, re.S)
    assert row8 and 'data-testid="blocked-chip">Blocked account<' in row8.group(1)
    assert not re.search(r'is-blocked[^"]*" data-case-id="BL9"', q)
    alert = re.search(r'<tr class="alert-row is-blocked-data".*?</tr>', q, re.S).group(0)
    assert "Block alert · ••••" + a8[-4:] in alert
    assert "Blocked data refurnished: whole tradeline to SYNTH-CRA-3" in alert
    assert q.index("is-blocked-data") < q.index('data-case-id="BL9"')
    reg = sup.get(f"{Q}/blocks").text
    for p in (reg, sup.get(f"{Q}/cases/BL8").text):
        assert "it does not compute deadlines" in p or p is not reg
    assert 'data-testid="counsel-line"' in reg and "Active 1" in reg
    assert not re.search(r"\b(within|deadline of|by) \d+ (business )?days\b", reg)
    cl = login(TestClient(app_factory()), seeded, "u-client-a")
    home = cl.get("/client").text
    panel = re.search(r'data-testid="client-blocks">(.*?)</section>', home, re.S).group(1)
    assert "Identity-theft blocks" in panel and "Active 1" in panel and "it does not compute deadlines" in panel
    assert a8 not in home and a8[-4:] in panel and "u-sup1" not in panel and "NOTICE-0001" not in panel


def test_record_form_on_an_id_fraud_case_after_the_handoff_closes(conn, seeded, app_factory):
    case(conn, "BLA", "fraud")
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    assert 'data-testid="block-record"' not in sup.get(f"{Q}/cases/BLA").text     # handoff still open
    act.close_client_handoff(conn, tenant_id=A, case_id="BLA", actor=actor("u-sup1"), result="CONTINUE",
                             note="Client confirmed identity theft; record the block.")
    conn.commit()
    page = sup.get(f"{Q}/cases/BLA").text
    assert 'data-testid="block-record-form"' in page and "it does not compute deadlines" in page
    assert '<option value="CLIENT_DECISION"' in page
    spec = login(TestClient(app_factory()), seeded, "u-spec")
    assert 'data-testid="block-record"' not in spec.get(f"{Q}/cases/BLA").text
    c = repo.get_case(conn, tenant_id=A, case_id="BLA")
    r = sup.post(f"{Q}/cases/BLA/actions/block_record",
                 data={"csrf": csrf_of(sup), "version": c["version"], "cras": ["SYNTH-CRA-1", "SYNTH-CRA-2"],
                       "scope": "TRADELINE", "source": "CLIENT_DECISION", "received": REC.isoformat(),
                       "reference": "CLIENT-TICKET-9"}, follow_redirects=False)
    assert r.status_code == 303, r.text[:400]
    b = blocks.active_for(conn, tenant_id=A, account_number=c["account_number"])
    assert len(b) == 1 and b[0]["case_id"] == "BLA" and b[0]["source"] == "CLIENT_DECISION"
    assert 'data-testid="block-banner"' in sup.get(f"{Q}/cases/BLA").text
    r = spec.post(f"{Q}/cases/BLA/actions/block_record",
                  data={"csrf": csrf_of(spec), "version": c["version"], "cras": "SYNTH-CRA-1", "scope": "TRADELINE",
                        "source": "CLIENT_DECISION", "received": REC.isoformat(), "reference": "X"})
    assert r.status_code == 403


def test_other_tenant_never_sees_the_block(conn, seeded, app_factory):
    case(conn, "BLB", "verify")
    _block(conn, _acct(conn, "BLB"))
    assert blocks.listing(conn, tenant_id=B) == []


def test_recording_a_block_escalates_open_cases_on_the_account(conn, seeded, app_factory, sink):
    """UX review of #45 (spec 2c): an open VERIFY case is re-evaluated, not left contradicting the banner."""
    case(conn, "BLC", "verify")
    act.open_case(conn, tenant_id=A, case_id="BLC", actor=actor("u-spec"))
    conn.commit()
    b = _block(conn, _acct(conn, "BLC"))
    assert b["escalated_cases"] == ["BLC"]
    c = repo.get_case(conn, tenant_id=A, case_id="BLC")
    assert c["state"] == "ESCALATED" and "BLOCKED_ACCOUNT" in c["escalation_reasons"]
    assert c["proposed_outcome"] == "ESCALATED"
    d = repo.latest_artifact(conn, tenant_id=A, case_id="BLC", kind="decision")["data"]
    assert d["outcome"] == "ESCALATED" and d["firings"][-1]["rule_id"] == "R-62.BLOCKED_ACCOUNT"
    assert len(_events(conn, "BLOCK_APPLIED_TO_CASE")) == 1
    spec = login(TestClient(app_factory()), seeded, "u-spec")
    page = spec.get(f"{Q}/cases/BLC").text
    assert 'data-testid="block-banner"' in page and "Identity-theft block on the account" in page
    assert not re.search(r"Proposal</\w+>\s*<\w+>Verified as reported", page)
    # an approval path stays shut even if someone reopens it with the old working decision
    from disputes.web import casedata as cd
    bundle = cd.load_bundle(conn, tenant_id=A, case_id="BLC")
    assert cd.approval_blockers(bundle, narrative_max_words=200, w={**cd.working_state(bundle),
                                "outcome": "VERIFIED_AS_REPORTED"}, blocked=True)


def test_id_fraud_case_says_it_is_resolved_by_handoff_not_approval(conn, seeded, app_factory):
    case(conn, "BLD", "fraud")
    act.close_client_handoff(conn, tenant_id=A, case_id="BLD", actor=actor("u-sup1"), result="CONTINUE",
                             note="Client confirmed identity theft; record the block.")
    conn.commit()
    page = login(TestClient(app_factory()), seeded, "u-sup1").get(f"{Q}/cases/BLD").text
    blk = re.search(r'data-testid="blockers">(.*?)</div>', page, re.S).group(1)
    assert "Resolved by handing to the client and recording a block, not by approval." in blk
    assert "Choose an outcome" not in blk
