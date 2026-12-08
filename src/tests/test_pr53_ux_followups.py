"""UX review of PR #53 (/mnt/project-files/ux/pr53-followups-review.md): must-fix 1 (timeline drawn at its rendered
size, one mark per shared date, ~120px high), must-fix 2 (plain "Triggered by" and outcome reasons in words) and
follow-ups 3-7. ALL DATA SYNTHETIC."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from disputes.rules import status as stmod
from disputes.web import views
from test_batch2_wiring import A, Q, _html, pack  # noqa: F401  (fixture)
from test_status import account, acdv, check_status, cycle, jenv, render  # noqa: F401  (fixture)
from test_web_support import app_factory, login, seeded  # noqa: F401  (fixtures)

CSS = (Path(__file__).resolve().parent.parent / "disputes/web/static/app.css").read_text()


# ---------------------------------------------------------------- must-fix 1: timeline
def _five_cycle_closed_view():
    """Five cycles; both lanes carry the same close date (21 Jan 2026): the screen-04 overlap."""
    hist = (("CURRENT", "2024-10-01"), ("CLOSED_BY_CONSUMER", "2026-01-21"))
    ev = [acdv(), account(history=hist, closed="2026-01-21")]
    ms = ["2025-12", "2026-01", "2026-02", "2026-03", "2026-04"]
    for m in ms:
        st = "CURRENT" if m < "2026-02" else "CLOSED_BY_CONSUMER"
        ev.append(cycle(m, st, closed="2026-01-21") if m >= "2026-02" else cycle(m, st))
    ev[-1] = cycle("2026-04", "CLOSED_BY_CONSUMER", closed="2026-01-21")
    return check_status(months=ms, evidence=ev, claims=[]).view


def test_timeline_is_drawn_at_its_rendered_size_with_body_size_text(jenv):
    v = _five_cycle_closed_view()
    t = v["timeline"]
    assert t["months"] and t["height"] == 120 and t["width"] <= stmod.TL_WIDTH + 8
    # no CSS scaling: the old "width: 100%; height: auto" rule is gone; labels are 14px in user units = px
    assert not re.search(r"\.st-tl-full\s*\{[^}]*width:\s*100%", CSS)
    assert re.search(r"\.st-tl\s*\{[^}]*font-size:\s*14px", CSS)
    svg = re.search(r"<svg.*?</svg>", render(jenv, v), re.S).group(0)
    assert f'width="{t["width"]}" height="120" viewBox="0 0 {t["width"]} 120"' in svg
    assert "style" not in svg.lower()                                     # CSP: no style attributes


def test_one_mark_per_shared_date_and_letters_never_overlap(jenv):
    t = _five_cycle_closed_view()["timeline"]
    closed = [k for k in t["ticks"] if k["field"] == "date_closed"]
    assert len(closed) == 1 and closed[0]["lanes"] == "both"            # one "C", spanning both lanes
    svg = re.search(r"<svg.*?</svg>", render(jenv, _five_cycle_closed_view()), re.S).group(0)
    assert svg.count('class="tl-letter"') == len(t["ticks"])
    xs = sorted(k["letter_x"] for k in t["ticks"])
    assert all(b - a >= stmod.TL_CHAR_PX + 4 for a, b in zip(xs, xs[1:]))


def test_different_dates_get_one_mark_per_lane_with_separated_letters():
    hist = (("CURRENT", "2024-10-01"), ("CLOSED_BY_CONSUMER", "2026-01-21"))
    ev = [acdv(), account(history=hist, closed="2026-01-22")]
    ms = ["2025-12", "2026-01", "2026-02", "2026-03"]
    ev += [cycle(m, "CURRENT" if m < "2026-02" else "CLOSED_BY_CONSUMER",
                 **({"closed": "2026-01-21"} if m >= "2026-02" else {})) for m in ms]
    t = check_status(months=ms, evidence=ev, claims=[]).view["timeline"]
    closed = sorted((k for k in t["ticks"] if k["field"] == "date_closed"), key=lambda k: k["letter_x"])
    assert [k["lanes"] for k in closed] == ["reported", "record"]
    assert closed[1]["letter_x"] - closed[0]["letter_x"] >= stmod.TL_CHAR_PX + 4


def test_month_labels_never_crowd():
    ms = [f"{y}-{m:02d}" for y in (2024, 2025) for m in range(1, 13)]
    ev = [acdv(), account(history=(("CURRENT", "2020-01-01"),))] + [cycle(m, "CURRENT") for m in ms]
    t = check_status(months=ms, evidence=ev, claims=[]).view["timeline"]
    shown = [a["x"] for a in t["axis"] if a["show"]]
    assert all(b - a >= stmod.TL_MONTH_LABEL_PX for a, b in zip(shown, shown[1:]))


# ---------------------------------------------------------------- must-fix 2: plain "Triggered by"
def test_r60_dofd_firings_in_plain_words_with_cycles_grouped():
    fs = [{"rule_id": "R-60.DOFD_MISMATCH", "detail": f"{m}: reported date of first delinquency 2026-02-03 vs our "
           "record 2025-12-07; never changed by the system, a supervisor decides with counsel"}
          for m in ("2026-04", "2026-05")]
    assert views.r60_trigger_words(fs) == [
        "Date of first delinquency: we report 3 Feb 2026, our record says 7 Dec 2025 (Apr and May 2026 cycles)"]
    blank = [{"rule_id": "R-60.DOFD_MISMATCH", "detail": "2026-05: reported date of first delinquency 2026-02-03 vs "
              "no date in our record; never changed by the system, a supervisor decides with counsel"}]
    assert views.r60_trigger_words(blank) == [
        "Date of first delinquency: we report 3 Feb 2026, our record has none (May 2026 cycle)"]
    rb = [{"rule_id": "R-60.RECORD_BLANK", "detail": stmod.RECORD_BLANK_TEXT + ". May 2026 cycle: we report date "
           "closed 2 May 2026, our record has none."}]
    assert views.r60_trigger_words(rb) == ["Date closed: we report 2 May 2026, our record has none (May 2026 cycle)"]
    assert views.cycles_words(["2025-12", "2026-01"]) == "Dec 2025 and Jan 2026 cycles"
    assert views.r60_trigger_words([{"rule_id": "R-60.DOFD_MISMATCH", "detail": "garbled"}]) == []


def test_outcome_reasons_mapped_through_the_label_table():
    f = {"rule_id": "R-10.OUTCOME", "detail": "precedence: escalation > MODIFY > VERIFY; reasons "
         "EVIDENCE_CONFLICT,CLAIM_UNRESOLVED"}
    w = views.outcome_words(f)
    assert w == ("Escalated (an escalation comes before Modify and Verify): Our records disagree; "
                 "A claim needs a finding")
    assert "EVIDENCE_CONFLICT" not in w and views.outcome_words({"detail": "all 1 month(s) MATCH"}) is None


def test_g9_decision_panel_triggered_by_and_rules_behind_the_proposal_in_words(conn, pack, app_factory, seeded):
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = re.sub(r"\s+", " ", _html(c, pack["G9"]))
    m = re.search(r'data-testid="esc-evidence">Triggered by: (.*?)\.</span>', h)
    assert m and m.group(1).startswith("Date of first delinquency: we report ") and "our record says" in m.group(1)
    assert re.search(r"\((?:\w{3} and )?\w{3} \d{4} cycles?\)", m.group(1)) and "2026-" not in m.group(1)
    assert "never changed by the system" not in m.group(1)
    o = re.search(r'data-testid="outcome-words">(.*?)</span>', h)
    assert o and "Our records disagree" in o.group(1) and "EVIDENCE_CONFLICT" not in o.group(1)


# ---------------------------------------------------------------- follow-ups 3-7
def test_dofd_row_values_in_ink_with_the_red_chip():
    assert re.search(r"tr\.st-mismatch\.st-dofd th, \.st-table tr\.st-mismatch\.st-dofd td \{ color: var\(--ink\); \}", CSS)


def test_record_blank_manual_step_sits_in_the_note_not_the_result_cell(jenv):
    ev = [acdv(), account(), cycle("2026-09", closed="2026-09-02")]
    v = check_status(months=["2026-09"], evidence=ev, claims=[]).view
    html = render(jenv, v)
    row = re.search(r'<tr id="st-2026-09-date_closed".*?</tr>', html, re.S).group(0)
    assert "Add a manual step" not in row and 'res-chip-missing">No record</span>' in row
    note = re.search(r'data-testid="status-record-blank">(.*?)</p>', html, re.S).group(1)
    assert "our record has none" in note and "Add a manual step if you find it." in note


def test_export_codes_as_words():
    assert views.code_words("ESCALATED") == "Escalated" and views.code_words("SYSTEM") == "by the system"
    assert views.code_words("EVIDENCE_MISSING") == "A record we need is missing"
    assert views.code_words("NOTE") == "Note" and views.code_words("SOME_NEW_CODE") == "Some new code"


def test_export_page_shows_words_and_keeps_codes_in_json(conn, pack, app_factory, seeded):
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        x = c.get(f"{Q}/cases/{pack['G9']}/export.html").text
    assert re.search(r'data-testid="export-proposed-outcome">Proposed outcome: <strong title="ESCALATED">Escalated'
                     r'</strong>', x)
    cells = re.findall(r'data-testid="export-firing-result">([^<]*)<', x)
    assert cells and not any(re.fullmatch(r"[A-Z_]{4,}", c) for c in cells)
    assert "(SYSTEM)" not in x
    assert re.search(r'outcome(?:&#34;|")\s*:\s*(?:&#34;|")ESCALATED', x)          # the JSON keeps the code


def test_claim_evidence_dates_in_display_format():
    assert views.plain("Our account record shows the date opened as 2024-10-01.") == \
        "Our account record shows the date opened as 1 Oct 2024."
    assert views.plain("cycle 2026-03") == "cycle Mar 2026"
