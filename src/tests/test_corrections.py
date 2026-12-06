"""R-56 correction propagation and tracker: AC-56.1 to AC-56.5 and UX-56.1 to UX-56.6
(docs/product/roadmap-2026-12.md §4, docs/ux/r56-r57-r59-design-notes.md)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from disputes import corrections as co
from disputes.agents.llm import OfflineLlmClient
from disputes.audit.verify import verify_all
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, StubResponseSink, acdv_to_dispute
from disputes.db import repo
from disputes.domain import ActorType
from disputes.web import actions as act
from disputes.web import casedata as cd
from disputes.web import export, views
from disputes.workflow import pipeline
from test_agents_helpers import FIXTURES
from test_web_support import A, B, actor, app_factory, case, csrf_of, login, seeded, sink  # noqa: F401

Q = "/ops/t/synthetic-tenant-0"
CRAS3 = ["SYNTH-CRA-1", "SYNTH-CRA-2", "SYNTH-CRA-3"]
REOPEN = dict(reason_code="DATA_UNVERIFIABLE", reason_text="The archive record for February cannot be verified.")


def _events(conn, cid, etype, tenant=A):
    return [e for e in repo.audit_events_for_case(conn, tenant_id=tenant, case_id=cid) if e["event_type"] == etype]


# ---------------------------------------------------------------- AC-56.1 on the fixture run
def test_every_approved_modify_has_one_correction_per_cra_furnished(conn, seeded):
    sor = MockSystemOfRecord(FIXTURES / "sor_accounts.jsonl")
    cfg = defaults()
    deps = pipeline.default_deps(sor, OfflineLlmClient(), cfg)
    envs = [json.loads(l) for l in (FIXTURES / "acdvs.jsonl").read_text().splitlines() if l.strip()]
    spec = actor("u-spec")
    checked = 0
    for env in sorted(envs, key=lambda e: e["fixture_meta"]["ingest_date"]):
        now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
        res = pipeline.process_dispute(conn, tenant_id=A, dispute=acdv_to_dispute(env), deps=deps, cfg=cfg, now=now)
        conn.commit()
        if res.case_id is None:
            continue
        c = repo.get_case(conn, tenant_id=A, case_id=res.case_id)
        if c["state"] != "DRAFT_READY" or c["proposed_outcome"] != "MODIFY":
            continue
        act.open_case(conn, tenant_id=A, case_id=res.case_id, actor=spec)
        try:
            act.approve(conn, tenant_id=A, case_id=res.case_id, actor=spec, sink=StubResponseSink())
        except act.ActionError:
            conn.rollback()
            continue
        conn.commit()
        rows = co.for_case(conn, tenant_id=A, case_id=res.case_id)
        furn = sor.get_furnishing(c["account_number"])["furnished_to"]
        assert sorted(r["cra"] for r in rows if r["cra"]) == sorted(furn)
        assert {r["cra"]: r["channel"] for r in rows if r["cra"]}[c["cra"]] == "ACDV_RESPONSE"
        assert all(r["channel"] == "AUD_STUB" for r in rows if r["cra"] and r["cra"] != c["cra"])
        w = cd.working_state(cd.load_bundle(conn, tenant_id=A, case_id=res.case_id))
        want = sorted((x["month"], x["corrected"]) for x in w["corrections"])
        for r in rows:
            assert sorted((x["month"], x["to"]) for x in r["changes"]) == want
        sor_row = [r for r in rows if r["channel"] == "SOR_UPDATE_INSTRUCTION"]
        assert len(sor_row) == 1 and sor_row[0]["record"]["months"] == sorted({m for m, _ in want})
        checked += 1
        if checked >= 8:
            break
    assert checked >= 3
    assert verify_all(conn)["ok"]


# ---------------------------------------------------------------- AC-56.2
@pytest.mark.parametrize("scenario", ["submitted", "out_of_scope"])
def test_verify_and_out_of_scope_have_no_corrections(conn, seeded, scenario):
    case(conn, "Z1", scenario)
    assert co.for_case(conn, tenant_id=A, case_id="Z1") == []
    assert views.corrections_panel(conn, repo.get_case(conn, tenant_id=A, case_id="Z1")) is None


# ---------------------------------------------------------------- AC-56.3 reopen and re-approve
def test_reopen_cancels_with_reason_and_reapproval_links_to_v2(conn, seeded):
    case(conn, "R1", "corrected")
    v1 = co.for_case(conn, tenant_id=A, case_id="R1")
    assert len(v1) == 4 and {r["state"] for r in v1} == {"GENERATED"} and {r["package_version"] for r in v1} == {1}
    assert len(_events(conn, "R1", "CORRECTION_GENERATED")) == 4
    act.reopen_submitted(conn, tenant_id=A, case_id="R1", actor=actor("u-sup1"), **REOPEN)
    conn.commit()
    after = co.for_case(conn, tenant_id=A, case_id="R1")
    assert {r["state"] for r in after} == {"CANCELLED"}
    assert all(r["state_reason"] == REOPEN["reason_text"] and r["state_role"] == "SUPERVISOR" for r in after)
    assert len(_events(conn, "R1", "CORRECTION_STATE_CHANGED")) == 4
    act.open_case(conn, tenant_id=A, case_id="R1", actor=actor("u-sup1"))
    act.approve(conn, tenant_id=A, case_id="R1", actor=actor("u-sup1"), sink=StubResponseSink())
    conn.commit()
    rows = co.for_case(conn, tenant_id=A, case_id="R1")
    v2 = [r for r in rows if r["package_version"] == 2]
    assert len(v2) == 4 and {r["state"] for r in v2} == {"GENERATED"}
    assert co.tally(rows) == {"bureaus": 3, "confirmed": 0, "unconfirmed": 3, "version": 2}
    assert verify_all(conn)["ok"]
    p = views.corrections_panel(conn, repo.get_case(conn, tenant_id=A, case_id="R1"))
    assert [g["version"] for g in p["earlier"]] == [1] and p["earlier"][0]["cancelled"] == 4


def test_cancel_needs_a_ten_character_reason_and_transitions_are_audited(conn, seeded):
    case(conn, "R2", "corrected")
    cid = co.for_case(conn, tenant_id=A, case_id="R2")[1]["correction_id"]
    with pytest.raises(co.CorrectionError):
        co.set_state(conn, tenant_id=A, correction_id=cid, state="CANCELLED", actor_type=ActorType.HUMAN,
                     actor_id="u-sup1", actor_role="SUPERVISOR", reason="short")
    conn.rollback()
    with conn.transaction():
        co.set_state(conn, tenant_id=A, correction_id=cid, state="CONFIRMED_NEXT_CYCLE",
                     actor_type=ActorType.SYSTEM, actor_id="system:next-cycle")
    ev = _events(conn, "R2", "CORRECTION_STATE_CHANGED")[-1]["payload"]
    assert ev["from"] == "GENERATED" and ev["to"] == "CONFIRMED_NEXT_CYCLE"
    assert co.tally(co.for_case(conn, tenant_id=A, case_id="R2"))["confirmed"] == 1


def test_no_furnishing_record_corrects_the_sending_cra_only():
    assert co.furnished_to([], "SYNTH-CRA-2") == ["SYNTH-CRA-2"]
    ev = [{"evidence_id": "EV-FURNISHING", "content": {"furnished_to": ["SYNTH-CRA-1"]}}]
    assert co.furnished_to(ev, "SYNTH-CRA-3") == ["SYNTH-CRA-1", "SYNTH-CRA-3"]


def test_rating_words_are_plain():
    assert views.rating_words("PH_R30") == "30 days late" and views.rating_words("PH_R0_CURRENT") == "Current"
    assert views.rating_words("0") == "Current" and views.rating_words("2") == "60 days late"
    assert views.rating_words("XYZ") == "XYZ"


def test_next_cycle_uses_the_cycle_day_or_month_end():
    from datetime import date
    assert co.next_cycle(date(2026, 12, 6), 15) == ("2026-12", date(2026, 12, 15))
    assert co.next_cycle(date(2026, 12, 20), 15) == ("2027-01", date(2027, 1, 15))
    assert co.next_cycle(date(2026, 2, 3), None) == ("2026-02", date(2026, 2, 28))


# ---------------------------------------------------------------- UX-56.1 to 56.3: case view
def test_ops_panel_after_claims_with_tally_rows_and_not_sent(conn, seeded, app_factory):
    case(conn, "P1", "corrected")
    case(conn, "P2", "modify")                                      # not yet approved: no panel
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get(f"{Q}/cases/P1").text
    assert h.index('id="claims"') < h.index('id="corrections"') < h.index('id="draft"')
    assert "Corrections: 3 bureaus, 0 confirmed next cycle" in h and 'data-testid="corrections-tally"' in h
    rows = re.findall(r'data-testid="correction-row" data-state="(\w+)"', h)
    assert rows == ["GENERATED"] * 4
    assert "SYNTH-CRA-1 · sent the dispute" in h and "Client&#39;s system of record" in h
    assert h.count("(not sent)") >= 4 and "Feb 2026: 60 days late → 30 days late" in h and "Metro 2 mapping is verified" in h
    assert 'id="corrections"' not in sup.get(f"{Q}/cases/P2").text
    stub = re.search(rf'href="({Q}/cases/P1/corrections/COR-P1-v1-SYNTH-CRA-2)"', h).group(1)
    s = sup.get(stub).text
    assert "NOT SENT" in s and 'data-testid="r47-banner"' in s and "placeholder-aud-0.1" in s
    assert 'class="demo-band"' in s and "60 days late → 30 days late" in s
    assert sup.get(f"{Q}/cases/P1/corrections/COR-P1-v1-SOR").status_code == 404


# ---------------------------------------------------------------- UX-56.4 queue view
def test_queue_view_corrections_not_confirmed_count_matches_rows(conn, seeded, app_factory):
    case(conn, "Q1", "corrected")
    case(conn, "Q2", "corrected")
    case(conn, "Q3", "submitted")
    with conn.transaction():
        for r in co.for_case(conn, tenant_id=A, case_id="Q2"):
            co.set_state(conn, tenant_id=A, correction_id=r["correction_id"], state="CONFIRMED_NEXT_CYCLE",
                         actor_type=ActorType.SYSTEM, actor_id="system:next-cycle")
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get(f"{Q}/queue?view=corrections").text
    n = int(re.search(r'data-testid="corrections-count">(\d+)<', h).group(1))
    ids = re.findall(r'data-case-id="([^"]+)"', h)
    assert n == len(ids) == 1 and ids == ["Q1"]
    assert "Correction generated, 3 of 3 bureaus unconfirmed" in h and "Next cycle " in h
    conn.execute("UPDATE cra_corrections SET expected_file_date = %s WHERE case_id = 'Q1'",
                 (views.local_today() - timedelta(days=3),))
    conn.commit()
    h = sup.get(f"{Q}/queue?view=corrections").text
    assert 'data-testid="corr-overdue">Next cycle overdue · 3 days<' in h
    p = sup.get(f"{Q}/cases/Q1").text
    assert "next cycle overdue since" in p and 'data-testid="corr-overdue"' in p


# ---------------------------------------------------------------- UX-56.5 portal + AC-56.4 isolation
def test_portal_counts_link_to_lists_with_matching_rows_and_tenant_isolation(conn, seeded, app_factory):
    case(conn, "C1", "corrected")
    case(conn, "C2", "corrected")
    case(conn, "C3", "corrected", tenant=B)
    conn.execute("UPDATE cra_corrections SET expected_file_date = %s WHERE case_id = 'C1'",
                 (views.local_today() - timedelta(days=3),))
    conn.commit()
    c = login(TestClient(app_factory()), seeded, "u-client-a")
    h = c.get("/client").text
    waiting = int(re.search(r'data-testid="corr-waiting">(\d+)<', h).group(1))
    older = int(re.search(r'data-testid="corr-older">(\d+)<', h).group(1))
    assert (waiting, older) == (2, 1)
    for key, n in (("waiting", waiting), ("older", older)):
        rows = re.findall(r'data-testid="client-case-row">\s*<td><a href="/client/cases/([^"]+)"', c.get(f"/client?corr={key}").text)
        assert len(rows) == n and "C3" not in rows
    assert "3 bureaus, 0 confirmed" in h
    page = c.get("/client/cases/C1").text
    assert "Corrections: 3 bureaus, 0 confirmed; next cycle overdue since" in page and "Your system of record" in page
    assert "/corrections/COR-" not in page and "u-spec" not in page and "(specialist)" not in page
    assert c.get("/client/cases/C3").status_code == 404
    assert c.get(f"{Q}/cases/C1/corrections/COR-C1-v1-SYNTH-CRA-2").status_code in (403, 404)
    ex = export.build_export(conn, tenant_id=A, case_id="C1", masked=True)
    assert len(ex["corrections"]) == 4 and all("(not sent)" in x["channel_label"] for x in ex["corrections"])
    assert 'data-testid="export-corrections"' in c.get("/client/cases/C1/export.html").text


# ---------------------------------------------------------------- AC-56.5 / UX-56.6 claim-safe copy
def test_new_templates_pass_the_r51_scan_and_never_say_sent_without_not_sent():
    from test_package_build import BANNED, R47
    web = Path(__file__).resolve().parents[1] / "disputes" / "web" / "templates"
    texts = {n: (web / n).read_text(encoding="utf-8") for n in ("_corrections.html", "ops_aud_stub.html")}
    exp = (web / "export.html").read_text(encoding="utf-8")
    texts["export-corrections"] = exp[exp.index("export-corrections"):exp.index("</section>", exp.index("export-corrections"))]
    texts["labels"] = " ".join(co.CHANNEL_LABELS.values()) + " " + " ".join(co.STATE_LABELS.values())
    for name, text in texts.items():
        text = text.replace(R47, "")
        for pat in BANNED + [r"reported to", r"updated at the bureau", r"we updated your records"]:
            assert not re.search(pat, text, re.IGNORECASE), (name, pat)
        for m in re.finditer(r"\bsent\b", text, re.IGNORECASE):
            assert text[max(0, m.start() - 4):m.start()].lower() == "not ", (name, text[m.start() - 20:m.end() + 5])
    assert all(v.endswith("(not sent)") for v in co.CHANNEL_LABELS.values())
