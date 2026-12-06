"""UXF-1 finding chips, UXF-2 escalated-case copy, UXF-4 account masking (roadmap-2026-12 §UXF)."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from disputes.db import repo
from disputes.web import views
from test_web_support import A, app_factory, case, csrf_of, login, seeded  # noqa: F401

Q = "/ops/t/synthetic-tenant-0"


def visible(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S))


@pytest.fixture
def spec(seeded, app_factory):
    return login(TestClient(app_factory()), seeded, "u-spec")


def test_uxf1_finding_and_month_labels(conn, spec):
    assert views.FINDING_LABELS == {"CONTRADICTED": "Our record holds", "SUPPORTED": "Consumer is right: correct it",
                                    "NOT_ADDRESSABLE": "Records can't tell"}
    case(conn, "F1", "modify")
    h = spec.get(f"{Q}/cases/F1").text
    assert '<span class="chip finding-CONTRADICTED">Our record holds</span>' in h
    assert '<span class="chip res-MISMATCH">Differs</span>' in h
    css = open("disputes/web/static/app.css").read()
    assert re.search(r"\.finding-CONTRADICTED\.chip \{ background: var\(--wash\)", css)
    assert re.search(r"\.finding-SUPPORTED\.chip \{ background: var\(--breached-bg\)", css)


def test_uxf2_specialist_on_escalated_case_sees_holder_reason_next_step_and_forms(conn, spec):
    case(conn, "E1", "fraud")
    # The escalated panel shows when no client handoff is open (UXF-3 hides it behind an open one).
    conn.execute("UPDATE client_handoffs SET closed_at = now(), close_result = 'CONTINUE' WHERE case_id = 'E1'")
    conn.commit()
    h = spec.get(f"{Q}/cases/E1").text
    assert "No actions are available" not in h and 'data-testid="no-actions"' not in h
    panel = visible(h[h.index('data-testid="escalated-panel"'):h.index('</aside>')])
    assert "With a supervisor" in panel and "Possible identity theft" in panel
    assert "Next step:" in panel and "fraud team" in panel and "Bureau due date" in panel
    assert 'data-testid="note-form"' in h and '?open=manual#manual-step"' in h
    tok = csrf_of(spec)
    assert "Triggered by: keyword: identity theft." in h
    r = spec.post(f"{Q}/cases/E1/actions/note", data={"csrf": tok, "note": "short"})
    assert r.status_code == 400 and "you wrote 5" in r.text
    assert ">short</textarea>" in r.text and 'aria-describedby="nt-hint nt-err"' in r.text
    r = spec.post(f"{Q}/cases/E1/actions/note", data={"csrf": tok, "note": "Consumer called; police report on file."},
                  follow_redirects=False)
    assert r.status_code == 303
    evs = repo.audit_events_for_case(conn, tenant_id=A, case_id="E1")
    notes = [e for e in evs if e["event_type"] == "REVIEW_ACTION" and e["payload"].get("action") == "NOTE"]
    assert len(notes) == 1 and notes[0]["payload"]["reason_text"].startswith("Consumer called")
    assert repo.get_case(conn, tenant_id=A, case_id="E1")["state"] == "ESCALATED"


def test_uxf4_account_masked_by_default_and_reveal_is_audited(conn, seeded, spec, app_factory):
    row = case(conn, "K1", "verify")
    full = row["account_number"]
    h = spec.get(f"{Q}/cases/K1").text
    assert full not in h and full[-4:] in h and 'data-testid="reveal-account"' in h
    r = spec.post(f"{Q}/cases/K1/actions/reveal_account", data={"csrf": csrf_of(spec)})
    assert r.status_code == 200 and f'data-testid="account-full">{full}<' in r.text
    ev_html = r.text[r.text.index('id="ev-EV-ACCOUNT"'):]
    assert full in ev_html[:ev_html.index("</div>")]                         # reveal unmasks evidence too
    ev = [e for e in repo.audit_events_for_case(conn, tenant_id=A, case_id="K1") if e["event_type"] == "CASE_FIELD_REVEALED"]
    assert len(ev) == 1 and ev[0]["actor_id"] == "u-spec" and ev[0]["payload"] == {"field": "account_number"}
    h = spec.get(f"{Q}/cases/K1").text
    assert full not in h and "Account number shown" in h                     # re-masked; history line
    aud = login(TestClient(app_factory()), seeded, "u-aud")
    assert full not in aud.get(f"{Q}/cases/K1").text
    assert aud.post(f"{Q}/cases/K1/actions/reveal_account", data={"csrf": csrf_of(aud)}).status_code == 200
    adm = login(TestClient(app_factory()), seeded, "u-admin")
    assert adm.post(f"{Q}/cases/K1/actions/reveal_account", data={"csrf": csrf_of(adm)}).status_code == 403


def test_uxf2_days_text_and_manual_step_open(conn, spec):
    from datetime import timedelta
    today = views.local_today()
    case(conn, "E2", "unaddressed", received=today - timedelta(days=29), due=today)
    h = spec.get(f"{Q}/cases/E2").text
    assert '<span data-testid="esc-days">due today</span>' in h
    assert re.search(r'<details class="manual-step" id="manual-step"\s+open', h)   # claim reason: open by default
    case(conn, "E3", "fraud", received=today - timedelta(days=29), due=today + timedelta(days=1))
    conn.execute("UPDATE client_handoffs SET closed_at = now(), close_result = 'CONTINUE' WHERE case_id = 'E3'")
    conn.commit()
    h = spec.get(f"{Q}/cases/E3").text
    assert '<span data-testid="esc-days">1 day left</span>' in h
    assert not re.search(r'<details class="manual-step" id="manual-step"\s+open', h)
    assert re.search(r'<details class="manual-step" id="manual-step"\s+open', spec.get(f"{Q}/cases/E3?open=manual").text)
