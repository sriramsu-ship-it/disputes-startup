"""R-54 /ops investigation panel: UX-54.1 to UX-54.10 (docs/ux/r54-investigation-log-design-note.md)."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from disputes.web import actions as act
from test_web_support import A, actor, app_factory, case, csrf_of, login, seeded  # noqa: F401

Q = "/ops/t/synthetic-tenant-0"
RAW = ("NOT_FOUND", "MANUAL_CHECK", "SoR", "NOTES_FREE_TEXT", "LEDGER_WINDOW")


@pytest.fixture
def staff(seeded, app_factory):
    return login(TestClient(app_factory()), seeded, "u-spec")


def visible_text(html: str) -> str:
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", html)


def _in_review(conn, cid):
    act.open_case(conn, tenant_id=A, case_id=cid, actor=actor("u-spec"))
    conn.commit()


def test_clean_case_is_one_line_and_first_panel(conn, staff):
    from disputes.investigation import log as inv
    case(conn, "U1", "verify", skip_steps=("NOTES_STRUCTURED", "NOTES_FREE_TEXT", "PRIOR_DISPUTES"))
    for t in ("NOTES_STRUCTURED", "NOTES_FREE_TEXT", "PRIOR_DISPUTES"):   # a case with nothing missing anywhere
        inv.record(conn, tenant_id=A, case_id="U1", step_type=t, source="SYSTEM_OF_RECORD", action="Read", result="FOUND")
    conn.commit()
    h = staff.get(f"{Q}/cases/U1").text
    body = h[h.index('class="case-body"'):]
    assert body.index('id="investigation"') < body.index('id="flags"')                        # UX-54.1
    assert "Required for payment history: 10 of 10 recorded" in h
    assert 'data-testid="decision-tally"' in h
    assert 'data-testid="inv-exceptions"' not in h and "All 11 steps recorded. No exceptions." in h  # UX-54.2
    assert re.search(r'<details class="steps-all">\s*<summary>Show all 11 steps', h)
    for raw in RAW:                                                                              # UX-54.3
        assert raw not in visible_text(h), raw
    assert 'disabled' not in re.search(r'<button[^>]*data-testid="approve-btn"[^>]*>', h).group(0)


def test_blocked_case_disables_approve_names_and_links_the_step(conn, staff):
    case(conn, "U2", "verify", skip_steps=("NOTES_FREE_TEXT",))
    _in_review(conn, "U2")
    h = staff.get(f"{Q}/cases/U2").text
    btn = re.search(r'<button[^>]*data-testid="approve-btn"[^>]*>', h).group(0)
    assert "disabled" in btn                                                                     # UX-54.4
    blocked = h[h.index('data-testid="approve-blocked"'):]
    blocked = blocked[:blocked.index("</p>")]
    assert 'href="#missing-notes_free_text"' in blocked and "Servicing notes (free text)" in blocked
    assert 'id="missing-notes_free_text"' in h and "Not recorded yet" in h
    assert "Required for payment history: 9 of 10 recorded" in h
    assert re.search(r'<details class="manual-step" id="manual-step"\s+open', h)                 # UX-54.5
    assert re.search(r'<option value="NOTES_FREE_TEXT"\s+selected', h)
    for raw in RAW:
        assert raw not in visible_text(h), raw


def test_manual_step_errors_keep_values_and_success_lands_on_the_row(conn, staff):
    case(conn, "U3", "verify", skip_steps=("NOTES_FREE_TEXT",))
    _in_review(conn, "U3")
    staff.get(f"{Q}/cases/U3")
    tok = csrf_of(staff)
    r = staff.post(f"{Q}/cases/U3/actions/manual_step", follow_redirects=False, data={
        "csrf": tok, "covers_step_type": "NOTES_FREE_TEXT", "source": "CLIENT_SERVICING", "result": "NOT_FOUND",
        "text": "short"})
    assert r.status_code == 400                                                                  # UX-54.6
    h = r.text
    assert 'role="alert"' in h and "you wrote 5" in h and 'href="#ms-text"' in h
    assert ">short</textarea>" in h and re.search(r'<option value="CLIENT_SERVICING"\s+selected', h)
    for ctl in ("ms-covers_step_type", "ms-source", "ms-result", "ms-text"):
        assert f'<label for="{ctl}">' in h
    r = staff.post(f"{Q}/cases/U3/actions/manual_step", follow_redirects=False, data={
        "csrf": tok, "covers_step_type": "NOTES_FREE_TEXT", "source": "CLIENT_SERVICING", "result": "NOT_FOUND",
        "text": "Asked servicing by phone; no free-text notes on file."})
    assert r.status_code == 303 and r.headers["location"].endswith("#step-11")                   # UX-54.7
    h = staff.get(r.headers["location"].split("#")[0]).text
    assert 'role="status"' in h and "Manual step added. Required steps: 10 of 10 recorded." in h
    assert 'id="step-11"' in h and "Written by analyst" in h
    assert "disabled" not in re.search(r'<button[^>]*data-testid="approve-btn"[^>]*>', h).group(0)


def test_auditor_sees_panel_without_form(conn, seeded, app_factory):
    case(conn, "U4", "verify", skip_steps=("NOTES_FREE_TEXT",))
    _in_review(conn, "U4")
    aud = login(TestClient(app_factory()), seeded, "u-aud")
    h = aud.get(f"{Q}/cases/U4").text
    assert 'data-testid="investigation-panel"' in h and 'data-testid="manual-step-form"' not in h
    r = aud.post(f"{Q}/cases/U4/actions/manual_step", data={"csrf": csrf_of(aud), "source": "OTHER", "result": "FOUND",
                                                            "text": "an auditor should not do this"})
    assert r.status_code == 403


def test_panel_has_no_inline_script_or_style_and_claim_safe_copy(conn, staff):
    case(conn, "U5", "verify", skip_steps=("LEDGER_WINDOW",))
    h = staff.get(f"{Q}/cases/U5").text
    panel = h[h.index('id="investigation"'):h.index('id="flags"')]
    assert "<script" not in panel and "style=" not in panel                                     # UX-54.9
    low = visible_text(panel).lower()
    for banned in ("investigation complete", "reasonable investigation", "compliant", "verified with the bureau"):
        assert banned not in low                                                                 # UX-54.10
    assert "placeholder, not verified" in low


def test_export_section_follows_summary_with_lead_sentence(conn, staff):
    case(conn, "U6", "verify")
    h = staff.get(f"{Q}/cases/U6/export.html").text
    assert h.index('id="sum-h"') < h.index('id="inv-h"')                                        # UX-54.8
    lead = re.search(r'data-testid="inv-lead">([^<]+)', h).group(1)
    assert lead.startswith("11 steps recorded, 10 of 10 required for payment history.")
    assert "Nothing found in 3 sources" in lead
    assert "placeholder, not verified (R-35)" in h


def test_routine_nothing_found_and_rule_step_are_not_exceptions(conn, staff):
    from disputes.investigation import log as inv
    case(conn, "U7", "modify")        # notes and earlier disputes are NOT_FOUND; rule step is MISMATCH
    inv.record(conn, tenant_id=A, case_id="U7", step_type="LEDGER_WINDOW", source="SYSTEM_OF_RECORD",
               action="Re-read", result="NOT_FOUND")
    conn.commit()
    h = staff.get(f"{Q}/cases/U7").text
    exc = h[h.index('data-testid="inv-exceptions"'):h.index("Show all")]
    assert "Ledger for the disputed months" in exc and "Nothing found" in exc     # still amber for the ledger
    for routine in ("Servicing notes", "Earlier disputes", "Outcome rule", "Differs"):
        assert routine not in exc, routine
    full = h[h.index('data-testid="inv-all"'):]
    assert "None on file" in full and "Proposes Modify" in full
    ex = staff.get(f"{Q}/cases/U7/export.html").text                               # export unchanged
    assert "Nothing found" in ex[ex.index('id="inv-h"'):]
