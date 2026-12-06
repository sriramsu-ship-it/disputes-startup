"""R-57 next-cycle consistency check: AC-57.1 to AC-57.4 and UX-57.1 to UX-57.6; plus the PM's R-56
follow-up (furnishing record missing is visible). docs/product/roadmap-2026-12.md §4."""
from __future__ import annotations

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from disputes import corrections as co
from disputes import cycle
from disputes.audit.verify import verify_all
from disputes.contracts_bridge import StubResponseSink
from disputes.db import repo
from disputes.domain import ArtifactKind
from disputes.web import actions as act
from disputes.web import casedata as cd
from disputes.web import export
from disputes.web.views import local_today
from disputes.workflow import jobs
from synthgen import nextcycle
from test_web_support import A, B, actor, app_factory, case, csrf_of, login, seeded  # noqa: F401

Q = "/ops/t/synthetic-tenant-0"
# UX review of #37: a next-cycle file cannot be dated in the future, so the tests age the open corrections
# to last month's cycle and use a file dated a few days ago.
_TODAY = local_today()
FILE_DATE = (_TODAY - timedelta(days=3)).isoformat()
CYCLE = (_TODAY.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def _age(conn):
    conn.execute("UPDATE cra_corrections SET effective_cycle = %s, expected_file_date = %s "
                 "WHERE effective_cycle > %s", (CYCLE, FILE_DATE, CYCLE))
    conn.commit()


def _file(conn, tmp_path, *, tenant=A, seed=1, rate=0.0, name="next.jsonl"):
    _age(conn)
    corrs = nextcycle.from_database(conn, tenant_id=tenant, cycle=CYCLE)
    lines, injected = nextcycle.build(corrs, tenant_id=tenant, cycle=CYCLE, file_date=FILE_DATE, seed=seed, rate=rate)
    p = tmp_path / name
    nextcycle.write(p, lines)
    return p, injected


def _deleted_case(conn, cid, tenant=A):
    case(conn, cid, "modify", tenant=tenant)
    sup, sup2 = actor("u-sup1"), actor("u-sup2")
    act.open_case(conn, tenant_id=tenant, case_id=cid, actor=sup)
    act.edit(conn, tenant_id=tenant, case_id=cid, actor=sup, reason_code="DATA_UNVERIFIABLE",
             reason_text="Cannot verify February 2026 from the archive.", outcome="DELETE", corrections=[],
             narrative="We are deleting the disputed tradeline because the February 2026 record cannot be verified.",
             claim_findings=None)
    act.approve(conn, tenant_id=tenant, case_id=cid, actor=sup, sink=StubResponseSink())
    act.second_approve(conn, tenant_id=tenant, case_id=cid, actor=sup2, sink=StubResponseSink())
    conn.commit()


def _events(conn, cid, etype):
    return [e for e in repo.audit_events_for_case(conn, tenant_id=A, case_id=cid) if e["event_type"] == etype]


# ---------------------------------------------------------------- AC-57.1: exactly the injected regressions
@pytest.mark.parametrize("seed", [11, 22, 33])
def test_check_flags_exactly_the_injected_regressions(conn, seeded, tmp_path, seed):
    for i in range(8):
        case(conn, f"K{i}", "corrected")
    _deleted_case(conn, "KD")
    p, injected = _file(conn, tmp_path, seed=seed, rate=0.3)
    assert injected                                                    # the seed injects at least one
    s = cycle.check_cycle(conn, tenant_id=A, path=p)
    alerts = cycle.open_alerts(conn, tenant_id=A)
    assert sorted(a["correction_id"] for a in alerts) == injected
    assert s["mismatched"] == len(injected) and s["confirmed"] == s["compared"] - len(injected) == 27 - len(injected)
    states = {r["correction_id"]: r["state"] for i in [*range(8)] for r in co.for_case(conn, tenant_id=A, case_id=f"K{i}") if r["cra"]}
    assert all(st == ("MISMATCH_NEXT_CYCLE" if cid in injected else "CONFIRMED_NEXT_CYCLE") for cid, st in states.items())
    assert verify_all(conn)["ok"]


# ---------------------------------------------------------------- AC-57.2: a deleted account reappears
def test_deleted_account_present_in_next_file_is_a_mismatch(conn, seeded, tmp_path):
    _deleted_case(conn, "D1")
    p, injected = _file(conn, tmp_path, rate=1.0)
    assert len(injected) == 3
    cycle.check_cycle(conn, tenant_id=A, path=p)
    conn.commit()
    rows = [r for r in co.for_case(conn, tenant_id=A, case_id="D1") if r["cra"]]
    assert {r["state"] for r in rows} == {"MISMATCH_NEXT_CYCLE"}
    assert {a["kind"] for a in cycle.open_alerts(conn, tenant_id=A)} == {"REAPPEARED"}
    sor = next(r for r in co.for_case(conn, tenant_id=A, case_id="D1") if not r["cra"])
    assert sor["state"] == "MISMATCH_NEXT_CYCLE"


# ---------------------------------------------------------------- AC-57.3: idempotent re-run; later check closes
def test_rerun_is_idempotent_and_a_later_clean_file_closes_the_alert(conn, seeded, tmp_path):
    case(conn, "I1", "corrected")
    p, injected = _file(conn, tmp_path, rate=1.0)
    first = cycle.check_cycle(conn, tenant_id=A, path=p)
    n_events = conn.execute("SELECT count(*) AS n FROM audit_events").fetchone()["n"]
    again = cycle.check_cycle(conn, tenant_id=A, path=p)
    assert again["rechecked"] is True and again["alerts_opened"] == first["alerts_opened"] == 3
    assert conn.execute("SELECT count(*) AS n FROM audit_events").fetchone()["n"] == n_events + 1
    assert conn.execute("SELECT count(*) AS n FROM reporting_alerts").fetchone()["n"] == 3
    assert len(_events(conn, "I1", "CYCLE_CHECKED")) == 1
    clean, _ = _file(conn, tmp_path, rate=0.0, name="clean.jsonl")
    s = cycle.check_cycle(conn, tenant_id=A, path=clean)
    assert s["confirmed"] == 3 and s["alerts_closed"] == 3 and cycle.open_alerts(conn, tenant_id=A) == []
    assert {r["state"] for r in co.for_case(conn, tenant_id=A, case_id="I1")} == {"CONFIRMED_NEXT_CYCLE"}
    assert len(_events(conn, "I1", "CYCLE_CHECKED")) == 2 and all(
        len(e["payload"]["file_sha256"]) == 64 for e in _events(conn, "I1", "CYCLE_CHECKED"))
    assert verify_all(conn)["ok"]


def test_accounts_without_a_correction_are_never_alerted_and_other_tenants_are_refused(conn, seeded, tmp_path):
    case(conn, "N1", "corrected")
    corrs = nextcycle.from_database(conn, tenant_id=A, cycle=CYCLE)
    bg = [{"cra": "SYNTH-CRA-1", "account_number": "SYNACCT9999999999", "payment_history": {"2026-02": "PH_R90"}}]
    lines, _ = nextcycle.build(corrs, tenant_id=A, cycle=CYCLE, file_date=FILE_DATE, seed=1, rate=0.0, background=bg)
    p = tmp_path / "bg.jsonl"
    nextcycle.write(p, lines)
    assert cycle.check_cycle(conn, tenant_id=A, path=p)["mismatched"] == 0
    with pytest.raises(cycle.CycleFileError):
        cycle.check_cycle(conn, tenant_id=B, path=p)
        conn.commit()


def test_generator_is_deterministic():
    k = [{"correction_id": f"C{i}", "cra": "SYNTH-CRA-1", "account_number": f"A{i}", "outcome": "MODIFY",
          "changes": [{"month": "2026-02", "from": "2", "to": "1", "field": "payment_rating"}]} for i in range(50)]
    a = nextcycle.build(k, tenant_id=A, cycle=CYCLE, file_date=FILE_DATE, seed=5)
    assert a == nextcycle.build(k, tenant_id=A, cycle=CYCLE, file_date=FILE_DATE, seed=5)
    assert 1 <= len(a[1]) <= 12                                         # about 10% of 50


def test_a_future_dated_file_is_refused(conn, seeded, tmp_path):
    case(conn, "FD", "corrected")
    _age(conn)
    corrs = nextcycle.from_database(conn, tenant_id=A, cycle=CYCLE)
    future = (_TODAY + timedelta(days=5)).isoformat()
    lines, _ = nextcycle.build(corrs, tenant_id=A, cycle=CYCLE, file_date=future, seed=1, rate=0.0)
    p = tmp_path / "future.jsonl"
    nextcycle.write(p, lines)
    with pytest.raises(cycle.CycleFileError, match="after today"):
        cycle.check_cycle(conn, tenant_id=A, path=p)


def test_worker_job_runs_the_check(conn, seeded, tmp_path):
    from disputes.config import defaults
    from disputes.workflow.worker import run_worker
    case(conn, "W1", "corrected")
    p, _ = _file(conn, tmp_path, rate=0.0)
    conn.commit()
    jobs.enqueue(conn, tenant_id=A, kind=cycle.KIND, payload={"path": str(p)})
    stats = run_worker(conn, cfg=defaults(), deps_for=lambda *a: None, max_jobs=1)
    assert stats["done"] == 1, stats
    assert {r["state"] for r in co.for_case(conn, tenant_id=A, case_id="W1")} == {"CONFIRMED_NEXT_CYCLE"}


# ---------------------------------------------------------------- UX-57.1 to 57.6 and AC-57.4
def test_queue_rows_tab_banner_actions_and_portal(conn, seeded, app_factory, tmp_path):
    case(conn, "F0", "fraud")
    case(conn, "U1", "corrected")
    case(conn, "U9", "verify")
    case(conn, "X1", "corrected", tenant=B)
    p, _ = _file(conn, tmp_path, rate=1.0)
    cycle.check_cycle(conn, tenant_id=A, path=p)
    conn.commit()
    pb, _ = _file(conn, tmp_path, tenant=B, rate=1.0, name="b.jsonl")
    cycle.check_cycle(conn, tenant_id=B, path=pb)
    conn.commit()
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get(f"{Q}/queue").text
    order = re.findall(r'data-case-id="([^"]+)"', h)
    assert order.index("F0") < order.index("U1") < order.index("U9")      # after ID fraud, before the rest
    assert "Re-reporting: Feb 2026 back to 60 days late" in h and "Expected 30 days late, found 60 days late" in h
    t = sup.get(f"{Q}/queue?view=alerts").text
    assert int(re.search(r'data-testid="alerts-count">(\d+)<', t).group(1)) == t.count('data-testid="alert-row"') == 3
    spec = login(TestClient(app_factory()), seeded, "u-spec")
    assert 'data-testid="view-alerts"' not in spec.get(f"{Q}/queue").text
    assert 'data-testid="alert-row"' not in spec.get(f"{Q}/queue").text
    c = sup.get(f"{Q}/cases/U1").text
    assert c.count('data-testid="alert-banner"') == 3 and "sha256 …" in c and "still reports Feb 2026 as 60 days late" in c
    aid = cycle.open_alerts(conn, tenant_id=A)[0]["alert_id"]
    tok = csrf_of(sup)
    r = sup.post(f"{Q}/cases/U1/actions/alert_ack", data={"csrf": tok, "alert_id": aid, "text": "short"})
    assert r.status_code == 400 and 'role="alert"' in r.text and ">short</textarea>" in r.text
    assert sup.post(f"{Q}/cases/U1/actions/alert_ack", data={"csrf": tok, "alert_id": aid,
                    "text": "Client is checking their furnishing job."}, follow_redirects=False).status_code == 303
    assert sup.post(f"{Q}/cases/U1/actions/alert_raise", data={"csrf": tok, "alert_id": aid,
                    "text": "Please fix February 2026 in your next file."}, follow_redirects=False).status_code == 303
    assert len(cycle.open_alerts(conn, tenant_id=A)) == 3                  # neither action closes it
    assert _events(conn, "U1", "REREPORTING_ALERT_ACKNOWLEDGED") and _events(conn, "U1", "REREPORTING_ALERT_RAISED_WITH_CLIENT")
    assert "Acknowledged by u-sup1" in sup.get(f"{Q}/queue?view=alerts").text
    assert spec.post(f"{Q}/cases/U1/actions/alert_ack", data={"csrf": csrf_of(spec), "alert_id": aid,
                     "text": "a specialist cannot do this"}).status_code == 403
    # re-check of the same file: no new row, banner shows the re-check
    cycle.check_cycle(conn, tenant_id=A, path=p)
    conn.commit()
    assert "Re-checked" in sup.get(f"{Q}/cases/U1").text
    assert sup.get(f"{Q}/queue?view=alerts").text.count('data-testid="alert-row"') == 3
    # portal: raised item and own-tenant mismatched count (AC-57.4, UX-57.5)
    cl = login(TestClient(app_factory()), seeded, "u-client-a")
    home = cl.get("/client").text
    assert home.count('data-testid="raised-alert-item"') == 1 and "Fix in your next furnishing file." in home
    assert re.search(r'data-testid="corr-mismatched"[^>]*>1<', home)
    assert 'data-testid="na-fix-h"' in home and "Fix in your next furnishing file (1)" in home
    assert "Note from your account team: Please fix February 2026" in home
    assert "Next check after next cycle" in sup.get(f"{Q}/queue?view=alerts").text
    # a later clean file closes everything; the client item disappears; the banner turns green
    clean, _ = _file(conn, tmp_path, rate=0.0, name="clean.jsonl")
    cycle.check_cycle(conn, tenant_id=A, path=clean)
    conn.commit()
    assert 'data-testid="raised-alert-item"' not in cl.get("/client").text
    page = sup.get(f"{Q}/cases/U1").text
    assert 'data-testid="alert-closed"' in page and "Alert closed." in page and 'data-testid="alert-banner"' not in page


# ---------------------------------------------------------------- PM follow-up on #35
def test_missing_furnishing_record_is_visible_and_audited(conn, seeded, app_factory):
    case(conn, "M1", "modify")
    b = cd.load_bundle(conn, tenant_id=A, case_id="M1")
    ev = [e for e in b.evidence if e["evidence_id"] != "EV-FURNISHING"]
    repo.put_artifact(conn, tenant_id=A, case_id="M1", kind=ArtifactKind.EVIDENCE, data=ev, created_by="test")
    conn.commit()
    spec = actor("u-spec")
    act.open_case(conn, tenant_id=A, case_id="M1", actor=spec)
    act.approve(conn, tenant_id=A, case_id="M1", actor=spec, sink=StubResponseSink())
    conn.commit()
    assert [r["cra"] for r in co.for_case(conn, tenant_id=A, case_id="M1") if r["cra"]] == ["SYNTH-CRA-1"]
    assert _events(conn, "M1", "CORRECTION_FURNISHING_UNKNOWN")
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get(f"{Q}/cases/M1").text
    assert 'data-testid="furnishing-missing"' in h and co.FURNISHING_MISSING in h
    ex = export.build_export(conn, tenant_id=A, case_id="M1")
    assert any(x["warning"] == co.FURNISHING_MISSING for x in ex["corrections"])
