"""R-49 guided case pack (level1-demo-brief.md §4, LC-04, LC-05). SYNTHETIC data only."""
from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from disputes.demo import guided
from test_web_support import app_factory  # noqa: F401  (pytest fixture)

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=ZoneInfo("America/New_York"))   # a Monday
TENANT = "synthetic-tenant-0"

EXPECTED = {  # gid: (state, proposed_outcome, escalation_reasons, suspicion, clock)
    "G1": ("DRAFT_READY", "VERIFIED_AS_REPORTED", [], "NONE", "ON_TRACK"),
    "G2": ("DRAFT_READY", "MODIFY", [], "NONE", "ON_TRACK"),
    "G3": ("ESCALATED", "ESCALATED", ["ID_FRAUD_SUSPECTED", "CLASS_CONFLICT"], "NONE", "ON_TRACK"),  # G-a3: coded PH, letter says fraud
    "G4": ("ESCALATED", "ESCALATED", ["EVIDENCE_CONFLICT"], "NONE", "ON_TRACK"),
    "G5": ("DRAFT_READY", "VERIFIED_AS_REPORTED", [], "HIGH", "ON_TRACK"),
    "G6": ("ESCALATED", "ESCALATED", ["DOC_UNREADABLE"], "NONE", "ON_TRACK"),
    "G7-PRIOR": ("SUBMITTED_STUB", "VERIFIED_AS_REPORTED", [], "NONE", None),
    "G7": ("DRAFT_READY", "VERIFIED_AS_REPORTED", [], "NONE", "ON_TRACK"),
    "G8": ("DRAFT_READY", "VERIFIED_AS_REPORTED", [], "NONE", "AT_RISK"),
}


def test_committed_guided_fixture_matches_a_fresh_build():
    with tempfile.TemporaryDirectory() as d:
        guided.write_fixture(Path(d))
        for name in ("acdvs.jsonl", "sor_accounts.jsonl", "sor_furnishing.jsonl"):
            assert (Path(d) / name).read_bytes() == (guided.FIXTURE_DIR / name).read_bytes(), name


def test_guided_accounts_and_controls_never_collide_with_background_fixtures():
    envs, accounts = guided.build_fixture(guided.FIXTURE_DIR.parent / guided.SRC_FIXTURE)
    bg_env = guided._load_jsonl(guided.FIXTURE_DIR.parent / guided.SRC_FIXTURE / "acdvs.jsonl")
    bg_accounts = {e["acdv"].get("account_number") for e in bg_env}
    bg_controls = {e["acdv"].get("control_number") for e in bg_env}
    assert not {e["acdv"]["account_number"] for e in envs} & bg_accounts
    assert not {e["acdv"]["control_number"] for e in envs} & bg_controls
    assert all(e["synthetic"] and e["acdv"]["synthetic"] for e in envs)
    assert {a["account_number"] for a in accounts} == {e["acdv"]["account_number"] for e in envs}


@pytest.fixture
def seeded(conn):
    from disputes import cli
    cli.seed_demo(conn, password="synthetic-test-pass")
    out = guided.seed_guided(conn, tenant_id=TENANT, now=NOW)
    return conn, out


def test_fresh_seed_puts_every_guided_case_in_its_expected_state(seeded):
    conn, out = seeded
    assert set(out) == set(EXPECTED)
    for gid, (state, proposal, reasons, suspicion, clock) in EXPECTED.items():
        c = conn.execute("SELECT * FROM cases WHERE tenant_id = %s AND case_id = %s", (TENANT, out[gid])).fetchone()
        assert c["state"] == state, gid
        assert c["proposed_outcome"] == proposal, gid
        assert list(c["escalation_reasons"]) == reasons, gid
        assert c["suspicion_level"] == suspicion, gid
        if clock:
            assert c["clock_state"] == clock, gid
    g7 = conn.execute("SELECT repeat_of_case_id FROM cases WHERE case_id = %s", (out["G7"],)).fetchone()
    assert g7["repeat_of_case_id"] == out["G7-PRIOR"]
    g3 = conn.execute("SELECT priority FROM cases WHERE case_id = %s", (out["G3"],)).fetchone()
    assert g3["priority"] >= 100
    # G3: no draft is written for an identity-fraud escalation.
    assert conn.execute("SELECT 1 FROM case_artifacts WHERE case_id = %s AND kind = 'draft'",
                        (out["G3"],)).fetchone() is None


def test_g8_sorts_above_every_on_track_case_and_below_id_fraud(seeded):
    conn, out = seeded
    from disputes.db import repo
    from disputes.web.views import OPEN_STATES
    order = [r["case_id"] for r in repo.list_cases(conn, tenant_id=TENANT, states=OPEN_STATES)]
    assert order[0] == out["G3"]
    assert order.index(out["G8"]) < min(order.index(out[g]) for g in ("G1", "G2", "G5", "G7"))


def test_g5_proposal_equals_g1_and_needs_a_second_approval(seeded):
    conn, out = seeded
    from disputes.contracts_bridge import StubResponseSink
    from disputes.domain import Role
    from disputes.web import actions as act
    g1, g5 = (conn.execute("SELECT proposed_outcome FROM cases WHERE case_id = %s", (out[g],)).fetchone()
              for g in ("G1", "G5"))
    assert g1["proposed_outcome"] == g5["proposed_outcome"] == "VERIFIED_AS_REPORTED"
    spec = act.Actor("u-specialist-1", Role.SPECIALIST, "Demo Specialist One (SYNTHETIC)")
    act.open_case(conn, tenant_id=TENANT, case_id=out["G5"], actor=spec)
    new = act.approve(conn, tenant_id=TENANT, case_id=out["G5"], actor=spec, sink=StubResponseSink())
    assert new["state"] == "AWAITING_SECOND_APPROVAL"


def test_every_guided_audit_timeline_starts_at_received_and_carries_a_label(seeded):
    conn, out = seeded
    for gid, case_id in out.items():
        ev = conn.execute("SELECT event_type, payload FROM audit_events WHERE case_id = %s ORDER BY event_id",
                          (case_id,)).fetchall()
        assert ev[0]["event_type"] == "CASE_CREATED", gid
        first_move = next(e["payload"] for e in ev if e["event_type"] == "STATE_CHANGED")
        assert first_move["from"] == "RECEIVED", gid
        lab = conn.execute("SELECT label, label_key, title, description FROM case_labels WHERE case_id = %s",
                           (case_id,)).fetchone()
        assert lab["label"] == "Guided" and lab["label_key"] == gid and lab["title"] and lab["description"]


def test_seeding_twice_is_a_no_op_and_the_demo_tenant_is_a_sandbox(seeded):
    conn, _ = seeded
    n = conn.execute("SELECT count(*) AS n FROM cases WHERE tenant_id = %s", (TENANT,)).fetchone()["n"]
    assert guided.seed_guided(conn, tenant_id=TENANT, now=NOW) == {}
    assert conn.execute("SELECT count(*) AS n FROM cases WHERE tenant_id = %s", (TENANT,)).fetchone()["n"] == n
    sb = {r["tenant_id"]: r["is_sandbox"] for r in conn.execute("SELECT tenant_id, is_sandbox FROM tenants")}
    assert sb[TENANT] is True and sb["synthetic-tenant-1"] is False


def test_audit_chain_verifies_after_seeding(seeded):
    conn, out = seeded
    from disputes.audit.verify import verify_case
    for case_id in out.values():
        assert verify_case(conn, tenant_id=TENANT, case_id=case_id)["ok"]


def test_guided_label_shows_in_the_queue_case_view_and_client_portal(conn, app_factory):
    from fastapi.testclient import TestClient
    from test_web_support import A, login
    from disputes.web import demo
    secrets = demo.seed_users(conn)
    conn.commit()
    out = guided.seed_guided(conn, tenant_id=A, now=NOW, approver_id="u-spec")
    conn.commit()
    staff = login(TestClient(app_factory()), secrets, "u-spec")
    q = staff.get(f"/ops/t/{A}/queue")
    assert q.status_code == 200 and q.text.count('data-testid="demo-label"') == 8   # G7-PRIOR is closed
    assert "Guided G8: At-risk deadline" in q.text
    v = staff.get(f"/ops/t/{A}/cases/{out['G4']}")
    assert v.status_code == 200 and "Forbearance evidence conflict." in v.text
    client = login(TestClient(app_factory()), secrets, "u-client-a")
    d = client.get("/client?period=all")
    assert d.status_code == 200 and d.text.count('data-testid="demo-label"') == 9
    c = client.get(f"/client/cases/{out['G1']}")
    assert c.status_code == 200 and "Clean verify." in c.text
