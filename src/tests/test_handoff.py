"""UXF-3: R-42 client handoff (PRD §6.1 Q14) and the R-40 portal period selector and Needs-your-action list."""
from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from disputes import handoff
from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.domain import Role
from disputes.web import actions as act
from disputes.web import portal, views
from disputes.workflow import pipeline
from test_agents_helpers import FIXTURES
from test_web_support import A, B, actor, app_factory, case, csrf_of, login, seeded, sink  # noqa: F401

Q = "/ops/t/synthetic-tenant-0"


def _events(conn, cid, tenant=A, etype=None):
    return [e for e in repo.audit_events_for_case(conn, tenant_id=tenant, case_id=cid)
            if etype is None or e["event_type"] == etype]


# ---------------------------------------------------------------- automatic on ID_FRAUD_SUSPECTED routing
def test_fraud_routed_case_opens_a_handoff_automatically_with_no_draft(conn, tenant):
    labels = [json.loads(l) for l in (FIXTURES / "labels.jsonl").read_text().splitlines() if l.strip()]
    envs = {json.loads(l)["case_id"]: json.loads(l) for l in (FIXTURES / "acdvs.jsonl").read_text().splitlines() if l.strip()}
    fraud = next(lab["case_id"] for lab in labels if "ID_FRAUD_SUSPECTED" in lab["gold"].get("escalation_reasons", []))
    env = envs[fraud]
    cfg = defaults()
    deps = pipeline.default_deps(MockSystemOfRecord(FIXTURES / "sor_accounts.jsonl"), OfflineLlmClient(), cfg)
    from datetime import datetime, timezone
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env), deps=deps, cfg=cfg, now=now)
    conn.commit()
    c = repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)
    if "ID_FRAUD_SUSPECTED" not in (c["escalation_reasons"] or []):
        pytest.skip("offline stand-in did not route this fixture as fraud")
    h = handoff.open_for(conn, tenant_id=tenant, case_id=res.case_id)
    assert c["state"] == "ESCALATED" and h and h["reason"] == "ID_FRAUD_SUSPECTED"
    assert h["cra_due_date"] == c["response_due_date"] and h["opened_by"].startswith("system")
    assert _events(conn, res.case_id, tenant, "CLIENT_HANDOFF_OPENED")
    from disputes.web import casedata as cd
    assert cd.load_bundle(conn, tenant_id=tenant, case_id=res.case_id).get("draft") is None


# ---------------------------------------------------------------- supervisor open, blocks approve, close
def test_open_moves_to_escalated_blocks_approve_and_close_continue_returns_to_review(conn, seeded, sink):
    case(conn, "H1", "verify")
    act.open_case(conn, tenant_id=A, case_id="H1", actor=actor("u-spec"))
    conn.commit()
    with pytest.raises(act.ActionForbidden):
        act.open_client_handoff(conn, tenant_id=A, case_id="H1", actor=actor("u-spec"), reason="POLICY_DECISION")
    conn.rollback()
    with pytest.raises(act.ActionError):
        act.open_client_handoff(conn, tenant_id=A, case_id="H1", actor=actor("u-sup1"), reason="OTHER",
                                reason_text="short")
    conn.rollback()
    act.open_client_handoff(conn, tenant_id=A, case_id="H1", actor=actor("u-sup1"), reason="CLIENT_RECORDS_NEEDED")
    conn.commit()
    c = repo.get_case(conn, tenant_id=A, case_id="H1")
    assert c["state"] == "ESCALATED"
    moved = _events(conn, "H1", etype="STATE_CHANGED")[-1]["payload"]
    assert moved["reason"] == "CLIENT_HANDOFF:CLIENT_RECORDS_NEEDED"
    with pytest.raises(act.ActionError):           # one open at a time
        act.open_client_handoff(conn, tenant_id=A, case_id="H1", actor=actor("u-sup1"), reason="POLICY_DECISION")
    conn.rollback()
    with pytest.raises(act.ActionError):           # take is refused while open
        act.take_for_review(conn, tenant_id=A, case_id="H1", actor=actor("u-sup1"))
    conn.rollback()
    with pytest.raises(act.ActionError):
        act.close_client_handoff(conn, tenant_id=A, case_id="H1", actor=actor("u-sup1"), result="CONTINUE", note="ok")
    conn.rollback()
    act.close_client_handoff(conn, tenant_id=A, case_id="H1", actor=actor("u-sup1"), result="CONTINUE",
                             note="Client sent the ledger; continue the investigation.")
    conn.commit()
    assert repo.get_case(conn, tenant_id=A, case_id="H1")["state"] == "IN_REVIEW"
    assert handoff.open_for(conn, tenant_id=A, case_id="H1") is None
    assert [h["close_result"] for h in handoff.history(conn, tenant_id=A, case_id="H1")] == ["CONTINUE"]
    closed = _events(conn, "H1", etype="CLIENT_HANDOFF_CLOSED")
    assert closed and closed[0]["actor_id"] == "u-sup1"


def test_approve_refused_while_handoff_open(conn, seeded, sink):
    case(conn, "H2", "verify")
    act.open_case(conn, tenant_id=A, case_id="H2", actor=actor("u-spec"))
    conn.commit()
    # a handoff opened by the system leaves an IN_REVIEW case ESCALATED; force the guard directly too
    conn.execute("INSERT INTO client_handoffs (tenant_id, case_id, reason, opened_by) VALUES (%s,'H2','POLICY_DECISION','test')", (A,))
    conn.commit()
    with pytest.raises(act.ActionError) as e:
        act.approve(conn, tenant_id=A, case_id="H2", actor=actor("u-spec"), sink=sink)
    conn.rollback()
    assert "client handoff open" in str(e.value)


def test_close_out_of_scope_and_closed_cases_cannot_be_handed_off(conn, seeded):
    case(conn, "H3", "fraud")                       # opened automatically
    assert handoff.open_for(conn, tenant_id=A, case_id="H3")["reason"] == "ID_FRAUD_SUSPECTED"
    act.close_client_handoff(conn, tenant_id=A, case_id="H3", actor=actor("u-sup1"), result="OUT_OF_SCOPE",
                             note="Client's fraud team confirmed identity theft; they handle it.")
    conn.commit()
    assert repo.get_case(conn, tenant_id=A, case_id="H3")["state"] == "OUT_OF_SCOPE"
    with pytest.raises(act.ActionError):
        act.open_client_handoff(conn, tenant_id=A, case_id="H3", actor=actor("u-sup1"), reason="POLICY_DECISION")
    conn.rollback()


def test_supervisor_forms_over_http(conn, seeded, app_factory):
    case(conn, "H4", "unaddressed")
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get(f"{Q}/cases/H4").text
    assert 'data-testid="handoff-open-form"' in h and 'data-testid="handoff-open"' not in h
    tok = csrf_of(sup)
    r = sup.post(f"{Q}/cases/H4/actions/handoff_open", data={"csrf": tok, "reason": "DELETE_PREAPPROVAL"},
                 follow_redirects=False)
    assert r.status_code == 303
    h = sup.get(f"{Q}/cases/H4").text
    assert 'data-testid="handoff-open"' in h and "Deletion needs your approval" in h
    assert 'data-testid="handoff-close-form"' in h and "Take for review" not in h
    spec = login(TestClient(app_factory()), seeded, "u-spec")
    hs = spec.get(f"{Q}/cases/H4").text
    assert 'data-testid="handoff-open"' in hs and 'data-testid="handoff-close-form"' not in hs
    assert spec.post(f"{Q}/cases/H4/actions/handoff_close", data={"csrf": csrf_of(spec), "result": "CONTINUE",
                                                                  "note": "a specialist cannot do this"}).status_code == 403


# ---------------------------------------------------------------- portal: Needs your action + period
def test_portal_lists_open_handoffs_first_with_reason_and_due_date(conn, seeded, app_factory):
    case(conn, "N1", "verify")
    case(conn, "N2", "fraud")
    case(conn, "N3", "fraud", tenant=B)
    c = login(TestClient(app_factory()), seeded, "u-client-a")
    h = c.get("/client").text
    na = h[h.index('data-testid="needs-action"'):h.index("</section>", h.index('data-testid="needs-action"'))]
    assert "N2" in na and "N3" not in na and "Possible identity theft" in na
    due = repo.get_case(conn, tenant_id=A, case_id="N2")["response_due_date"]
    assert str(due) in na
    rows = re.findall(r'data-testid="client-case-row">\s*<td><a href="/client/cases/([^"]+)"', h)
    assert rows[0] == "N2"                                             # open handoffs first in the list
    assert "Needs your action" in c.get("/client/cases/N2").text
    assert 'data-testid="client-handoff"' in c.get("/client/cases/N2").text
    assert portal.dashboard(conn, tenant_id=A)["needs_action"] == 1


def test_period_selector_changes_every_count_and_reconciles(conn, seeded, app_factory):
    today = views.local_today()
    first = today.replace(day=1)
    last_month_day = first - timedelta(days=3)
    case(conn, "M-NOW", "verify", received=first, due=first + timedelta(days=30))
    case(conn, "M-DONE", "submitted", received=first, due=first + timedelta(days=30))
    case(conn, "M-OLD", "at_risk", received=last_month_day, due=last_month_day + timedelta(days=30))
    cur, prev = first.strftime("%Y-%m"), last_month_day.strftime("%Y-%m")
    d_cur, d_prev, d_all = (portal.dashboard(conn, tenant_id=A, period=p) for p in (cur, prev, "all"))
    assert (d_cur["total"], d_prev["total"], d_all["total"]) == (2, 1, 3)
    assert d_cur["completed"] == 1 and d_prev["completed"] == 0
    assert d_prev["sla"]["AT_RISK"] == 1 and d_cur["sla"]["AT_RISK"] == 0
    for p, d in ((cur, d_cur), (prev, d_prev), ("all", d_all)):        # counts reconcile with the list
        rows = portal.case_list(conn, tenant_id=A, period=p)
        assert len(rows) == d["total"] and sum(r["completed"] for r in rows) == d["completed"]
    c = login(TestClient(app_factory()), seeded, "u-client-a")
    h = c.get("/client").text                                          # default = current month
    assert re.search(rf'<option value="{cur}"\s+selected', h) and "M-NOW" in h and "M-OLD" not in h
    h = c.get(f"/client?period={prev}").text
    assert "M-OLD" in h and "M-NOW" not in h
    assert portal.parse_period("garbage")[0] == cur


# ---------------------------------------------------------------- UX review of PR #33
def test_needs_action_lists_every_open_handoff_whatever_the_period(conn, seeded, app_factory):
    today = views.local_today()
    old = today.replace(day=1) - timedelta(days=40)
    case(conn, "P-OLD", "fraud", received=old, due=today + timedelta(days=2))   # received two months ago
    c = login(TestClient(app_factory()), seeded, "u-client-a")
    h = c.get("/client").text                                          # default period = this month
    na = h[h.index('data-testid="needs-action"'):h.index("</section>", h.index('data-testid="needs-action"'))]
    assert "P-OLD" in na and "Needs your action (1)" in na
    assert 'data-testid="needs-action-deadline"' in na and "2 days left" in na
    assert 'data-testid="as-of"' in h and "UTC" in h
    assert 'data-testid="needs-action-tile"' not in h
    assert 'alert-human' in c.get("/client/cases/P-OLD").text


def test_ops_shows_only_the_handoff_panel_while_open(conn, seeded, app_factory):
    case(conn, "E1", "fraud")
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get(f"{Q}/cases/E1").text
    assert 'data-testid="handoff-open"' in h and 'data-testid="escalated-panel"' not in h
    assert "Escalated for the same reason." in h


def test_handoff_forms_keep_values_and_show_inline_errors(conn, seeded, app_factory):
    case(conn, "F1", "unaddressed")
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    sup.get(f"{Q}/cases/F1")
    r = sup.post(f"{Q}/cases/F1/actions/handoff_open",
                 data={"csrf": csrf_of(sup), "reason": "OTHER", "reason_text": "too short"})
    assert r.status_code == 400
    h = r.text
    assert 'data-testid="handoff-open-error"' in h and 'role="alert"' in h
    assert ">too short</textarea>" in h and re.search(r'<option value="OTHER"\s+selected', h)
    assert 'aria-describedby="ho-text-hint ho-err"' in h
    assert h.index('id="ho-hint"') < h.index('id="ho-reason"')         # hint above the field
    case(conn, "F2", "fraud")
    sup.get(f"{Q}/cases/F2")
    r = sup.post(f"{Q}/cases/F2/actions/handoff_close",
                 data={"csrf": csrf_of(sup), "result": "OUT_OF_SCOPE", "note": "short"})
    assert r.status_code == 400
    assert 'data-testid="handoff-close-error"' in r.text and ">short</textarea>" in r.text
    assert re.search(r'<option value="OUT_OF_SCOPE"\s+selected', r.text)
