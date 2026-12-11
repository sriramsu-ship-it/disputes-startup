"""R-60 account status investigation: rule fixtures (every R-60.* rule incl. AC-60.3), a seeded property test over
10,000 random cases (AC-60.1) checked against the independent synthgen oracle, the checklist entries (AC-60.5),
the synthetic stratum (determinism, intent, oracle agreement through the real gather_evidence, furnishing and
identity helpers), and the case-view / export partials (UX-60.1-60.6). Synthetic data only."""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, select_autoescape

from disputes import reference
from disputes.domain import Category, Claim, Correction, EscalationReason, MonthResult
from disputes.investigation import log as inv
from disputes.rules.evidence import make_evidence
from disputes.rules.status import DOFD_DIFFERS, DOFD_NOTE, PLACEHOLDER_FOOTER, check_status, export_lines, \
    parse_status_claim
from synthgen import status as ss

NOW = datetime(2026, 10, 9, tzinfo=timezone.utc)
TEMPLATES = Path(__file__).resolve().parents[1] / "disputes" / "web" / "templates"
MISSING = EscalationReason.EVIDENCE_MISSING
CONFLICT = EscalationReason.EVIDENCE_CONFLICT


# ------------------------------------------------------------------ builders
def account(history=(("CURRENT", "2024-10-01"),), opened="2024-10-01", closed=None, dofd=None, paid=None, **extra):
    a = {"account_number": "SYNACCT0000000001", "synthetic": True,
         "status_history": [{"entry_id": f"H{i}", "status": s, "effective_date": d}
                            for i, (s, d) in enumerate(history, start=1)],
         "date_opened": opened, "date_closed": closed, "dofd": dofd, "date_paid": paid, **extra}
    return make_evidence("EV-ACCOUNT", "account", "mock_sor", NOW, a)


def cycle(month, status="CURRENT", day=15, opened="2024-10-01", closed=None, dofd=None, paid=None, **extra):
    c = {"cycle_month": month, "cycle_date": f"{month}-{day:02d}", "reported_account_status": status,
         "reported_date_opened": opened, "reported_date_closed": closed, "reported_dofd": dofd,
         "reported_date_paid": paid, "reported_compliance_condition_code": "NONE_PLACEHOLDER",
         "ledger_transactions": [], **extra}
    return make_evidence(f"EV-CYCLE-{month}", "cycle", "mock_sor", NOW, c)


def note(i, ntype, start="2025-03-01"):
    return make_evidence(f"EV-NOTE-{i}", "note", "mock_sor", NOW, {"note_id": f"N{i}", "type": ntype,
                                                                    "start_date": start, "synthetic": True})


def acdv(cra="SYNTH-CRA-1"):
    return make_evidence("EV-ACDV", "acdv", "acdv", NOW, {"cra": cra, "control_number": "SYNCN00000001"})


def claim(text, cid="C1", ctype="ACCOUNT_STATUS"):
    return Claim(cid, text, text, "A1", (0, len(text)), ctype, ())


def reasons(chk):
    return {(f.reason, f.rule_id) for f in chk.escalations}


def rule_ids(chk):
    return {f.rule_id for f in chk.escalations}


def row(chk, field, month=None):
    return next(r for r in chk.rows if r.field == field and (month is None or r.cycle_month == month))


def clean(months=("2026-09",), **acct_kw):
    return [acdv(), account(**acct_kw)] + [cycle(m) for m in months]


# ------------------------------------------------------------------ table and registration
def test_status_table_loads_and_agrees_with_the_independent_oracle_sets():
    t = reference.load("account_status_map")
    assert t["verified"] is False and t["source"] and t["table_id"] == "account_status_map"
    st = {e["code"]: e for e in t["entries"] if e["kind"] == "STATUS"}
    assert set(st) == ss.ORACLE_STATUSES
    assert {c for c, e in st.items() if e["policy_heavy"]} == ss.ORACLE_POLICY_HEAVY
    assert {c for c, e in st.items() if e["event_on_entry"]} == ss.ORACLE_EVENT_ON_ENTRY
    assert {(f, c) for c, e in st.items() for f in e["event_from"]} == ss.ORACLE_EVENT_PAIRS
    assert {e["code"] for e in t["entries"] if e["kind"] == "NOTE"} == ss.ORACLE_POLICY_NOTES
    assert "account_status_map" in reference.all_tables()     # picked up by the R-35 gate


# ------------------------------------------------------------------ clean verify
def test_all_fields_match_gives_no_escalation_and_no_correction():
    chk = check_status(months=["2026-09"], evidence=clean(), claims=[])
    assert chk.category == Category.ACCOUNT_STATUS
    assert chk.escalations == () and chk.corrections == ()
    assert [r.field for r in chk.rows] == ["account_status", "date_opened", "date_closed", "dofd", "date_paid"]
    assert all(r.result == MonthResult.MATCH for r in chk.rows)
    assert set(row(chk, "account_status").evidence_ids) == {"EV-CYCLE-2026-09", "EV-ACCOUNT"}
    assert chk.view["headline"] == "Sep 2026 cycle: status Current matches our record. All 4 dates match."
    assert chk.view["column_reported"] == "We report (SYNTH-CRA-1, Sep 2026 cycle)"


# ------------------------------------------------------------------ MODIFY rules
def test_non_policy_status_mismatch_corrects_status_and_the_blank_closed_date():
    ev = [acdv(), account(history=(("CURRENT", "2024-10-01"), ("CLOSED_BY_CONSUMER", "2026-08-20")), closed="2026-08-20"),
          cycle("2026-09", "CURRENT")]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert chk.escalations == ()
    assert chk.corrections == (Correction("2026-09", "account_status", "CURRENT", "CLOSED_BY_CONSUMER"),
                               Correction("2026-09", "date_closed", None, "2026-08-20"))
    assert chk.view["headline"].startswith("Sep 2026 cycle: we report Current; our record shows Closed by consumer "
                                           "(since 20 Aug 2026).")
    assert chk.view["headline"].endswith("Fields to correct: status, date closed.")


def test_date_opened_mismatch_corrects_date_opened():
    ev = clean()
    ev[2] = cycle("2026-09", opened="2024-11-01")
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert chk.escalations == ()
    assert chk.corrections == (Correction("2026-09", "date_opened", "2024-11-01", "2024-10-01"),)


@pytest.mark.parametrize("field, kw", [("date_paid", {"paid": "2026-01-02"}), ("date_closed", {"closed": "2026-02-03"})])
def test_furnished_date_with_blank_record_is_no_record_and_escalates(field, kw):
    """UX review PR #51 item 3: we report a date, our record is blank -> "No record" (amber), EVIDENCE_MISSING,
    never a correction to blank."""
    ev = clean()
    ev[2] = cycle("2026-09", **kw)
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert chk.corrections == ()
    assert (MISSING, "R-60.RECORD_BLANK") in reasons(chk) and "R-60.DOFD_MISMATCH" not in rule_ids(chk)
    assert "R-60.EVIDENCE_MISSING" not in rule_ids(chk)       # PM ruling 2026-12-08: its own rule ID
    f = next(e for e in chk.escalations if e.rule_id == "R-60.RECORD_BLANK")
    assert f.detail.startswith("we furnish a date but our record is blank") and "our record has none" in f.detail
    # UX review PR #53 item 4: the headline says each thing once
    lab = {"date_paid": "Date paid", "date_closed": "Date closed"}[field]
    day = {"date_paid": "2 Jan 2026", "date_closed": "3 Feb 2026"}[field]
    assert chk.view["headline"] == (f"Sep 2026 cycle: status Current matches. {lab}: we report {day}; our record has "
                                    "none. A supervisor decides; the system never changes it to blank.")
    assert row(chk, field).result == MonthResult.NO_DATA and row(chk, field).record is None
    r = next(x for x in chk.view["rows"] if x["field"] == field)
    assert r["result_words"] == "No record" and r["record_blank"]
    assert chk.view["result"] == "NO_DATA" and chk.view["no_record_fields"] == [field.replace("_", " ")]
    assert ss.status_findings({"status_history": [{"entry_id": "H1", "status": "CURRENT", "effective_date": "2024-10-01"}],
                               "date_opened": "2024-10-01", "date_closed": None, "dofd": None, "date_paid": None,
                               "cycles": [{**ev[2].content}]}, ["2026-09"])["reasons"] == ["EVIDENCE_MISSING"]


def test_record_date_after_the_cycle_date_counts_as_blank_for_that_cycle():
    ev = [acdv(), account(history=(("CURRENT", "2024-10-01"), ("CLOSED_BY_CONSUMER", "2026-09-20")), closed="2026-09-20"),
          cycle("2026-09")]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert chk.escalations == () and chk.corrections == ()
    assert row(chk, "date_closed").record is None and row(chk, "account_status").record == "CURRENT"


# ------------------------------------------------------------------ DOFD (never corrected)
@pytest.mark.parametrize("reported, record", [("2025-06-11", "2025-05-11"), (None, "2025-05-11"), ("2025-05-11", None)])
def test_dofd_mismatch_escalates_conflict_and_is_never_corrected(reported, record):
    hist = (("CURRENT", "2024-10-01"), ("DELINQUENT", "2025-05-11"))
    ev = [acdv(), account(history=hist, dofd=record), cycle("2026-09", "DELINQUENT", dofd=reported)]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert (CONFLICT, "R-60.DOFD_MISMATCH") in reasons(chk)
    assert chk.corrections == ()
    r = next(x for x in chk.view["rows"] if x["field"] == "dofd")
    if record is None:      # UX item 3: our record has no DOFD -> "No record", still escalated (with counsel)
        assert r["result"] == "NO_DATA" and r["result_words"] == "No record"
        assert (MISSING, "R-60.RECORD_BLANK") in reasons(chk)
        # UX review PR #53 item 4: one sentence for the blank record, "never blank" once at the end
        assert "Date of first delinquency: we report 11 May 2025; our record has none." in chk.view["headline"]
        assert chk.view["headline"].endswith("A supervisor decides, with counsel; the system never changes it to blank.")
    else:
        assert r["result"] == "MISMATCH" and r["result_words"] == DOFD_DIFFERS
        assert "Date of first delinquency differs." in chk.view["headline"]
        assert chk.view["headline"].endswith("A supervisor decides, with counsel.")
    assert chk.view["dofd_differs"] and chk.view["dofd_note"] == DOFD_NOTE
    assert "R-60" not in chk.view["headline"] and "dofd" not in chk.view["headline"]
    assert "correct" not in chk.view["headline"].lower().replace("never changes", "")


def test_dofd_mismatch_with_another_correctable_mismatch_still_has_no_dofd_correction():
    hist = (("CURRENT", "2024-10-01"), ("DELINQUENT", "2025-05-11"))
    ev = [acdv(), account(history=hist, dofd="2025-05-11"), cycle("2026-09", "DELINQUENT", opened="2024-12-01",
                                                                     dofd="2025-07-01")]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert {c.field for c in chk.corrections} == {"date_opened"}
    assert "R-60.DOFD_MISMATCH" in rule_ids(chk)
    assert "Fields to correct" not in chk.view["headline"]          # escalated: no correction wording


# ------------------------------------------------------------------ policy events (AC-60.3)
def test_ac60_3_settled_in_period_escalates_conflict_with_rule_id():
    hist = (("CURRENT", "2024-10-01"), ("DELINQUENT", "2025-04-12"), ("SETTLED", "2026-09-03"))
    ev = [acdv(), account(history=hist, dofd="2025-04-12", closed="2026-09-03", paid="2026-09-03"),
          cycle("2026-09", "SETTLED", dofd="2025-04-12", closed="2026-09-03", paid="2026-09-03")]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[claim("I settled it in September.")])
    assert all(r.result == MonthResult.MATCH for r in chk.rows)
    assert reasons(chk) == {(CONFLICT, "R-60.POLICY_EVENT")}
    assert chk.corrections == ()
    p = chk.view["policy_notes"]
    assert len(p) == 1 and p[0]["event"] == "SETTLED" and p[0]["date"] == "2026-09-03"
    assert p[0]["evidence_ids"] == ["EV-ACCOUNT"] and p[0]["source"] == "status history H3"
    assert p[0]["text"] == "Settled on 3 Sep 2026, inside the disputed period: a supervisor decides."
    assert "R-60.POLICY_EVENT" in chk.view["rule_ids"]


def test_settled_before_the_period_is_not_an_event():
    hist = (("CURRENT", "2024-10-01"), ("SETTLED", "2026-07-31"))
    ev = [acdv(), account(history=hist, closed="2026-07-31"), cycle("2026-09", "SETTLED", closed="2026-07-31")]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert chk.escalations == () and chk.corrections == ()


def test_charged_off_then_paid_in_period_is_an_event_paid_without_charge_off_is_not():
    hist = (("CURRENT", "2024-10-01"), ("DELINQUENT", "2025-01-10"), ("CHARGED_OFF", "2025-07-10"),
            ("PAID_IN_FULL", "2026-09-01"))
    ev = [acdv(), account(history=hist, dofd="2025-01-10", paid="2026-09-01"),
          cycle("2026-09", "PAID_IN_FULL", dofd="2025-01-10", paid="2026-09-01")]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert reasons(chk) == {(CONFLICT, "R-60.POLICY_EVENT")}
    assert chk.view["policy_notes"][0]["label"] == "Charged off, then paid in full"
    hist2 = (("CURRENT", "2024-10-01"), ("PAID_IN_FULL", "2026-09-01"))
    ev2 = [acdv(), account(history=hist2, paid="2026-09-01"), cycle("2026-09", "PAID_IN_FULL", paid="2026-09-01")]
    assert check_status(months=["2026-09"], evidence=ev2, claims=[]).escalations == ()


def test_transferred_in_period_is_an_event():
    hist = (("CURRENT", "2024-10-01"), ("TRANSFERRED_OR_SOLD", "2026-08-20"))
    ev = [acdv(), account(history=hist, closed="2026-08-20"), cycle("2026-08", "CURRENT"),
          cycle("2026-09", "TRANSFERRED_OR_SOLD", closed="2026-08-20")]
    chk = check_status(months=["2026-08", "2026-09"], evidence=ev, claims=[])
    assert reasons(chk) == {(CONFLICT, "R-60.POLICY_EVENT")}


@pytest.mark.parametrize("ntype", ["BANKRUPTCY", "SETTLEMENT"])
def test_bankruptcy_or_settlement_note_is_an_event_at_any_date(ntype):
    chk = check_status(months=["2026-09"], evidence=clean() + [note(1, ntype, "2019-01-01")], claims=[])
    assert reasons(chk) == {(CONFLICT, "R-60.POLICY_EVENT")}
    assert chk.view["policy_notes"][0]["evidence_ids"] == ["EV-NOTE-1"]
    assert "on file" in chk.view["policy_notes"][0]["text"]


def test_hardship_note_is_not_a_status_policy_event():
    assert check_status(months=["2026-09"], evidence=clean() + [note(1, "HARDSHIP")], claims=[]).escalations == ()


@pytest.mark.parametrize("reported, history", [
    ("DELINQUENT", (("CURRENT", "2024-10-01"), ("CHARGED_OFF", "2025-06-01"))),
    ("CHARGED_OFF", (("CURRENT", "2024-10-01"), ("DELINQUENT", "2025-06-01"))),
    ("PAID_IN_FULL", (("CURRENT", "2024-10-01"), ("SETTLED", "2025-06-01"))),
])
def test_policy_heavy_status_mismatch_is_escalated_never_corrected(reported, history):
    ev = [acdv(), account(history=history), cycle("2026-09", reported)]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert (CONFLICT, "R-60.POLICY_STATUS") in reasons(chk)
    assert not any(c.field == "account_status" for c in chk.corrections)
    # PM ruling 2026-12-08 (4): always escalated, never corrected, also through decide() and over several cycles
    from disputes.domain import Classification, Outcome, Route
    from disputes.rules.outcome import decide
    c = frozenset({Category.ACCOUNT_STATUS})
    ev2 = [acdv(), account(history=history), cycle("2026-08", reported), cycle("2026-09", reported)]
    chk2 = check_status(months=["2026-08", "2026-09"], evidence=ev2, claims=[])
    assert not any(c_.field == "account_status" for c_ in chk2.corrections)
    assert sum(f.rule_id == "R-60.POLICY_STATUS" for f in chk2.escalations) == 2
    for k in (chk, chk2):
        dec = decide(classification=Classification(c, c, c, (), None, Route.INVESTIGATE), comparisons=[],
                     evidence=ev2, claims=[], category_checks=(k,))
        assert dec.outcome == Outcome.ESCALATED and EscalationReason.EVIDENCE_CONFLICT in dec.escalation_reasons
        assert not any(getattr(x, "field", None) == "account_status" for x in dec.corrections)


# ------------------------------------------------------------------ missing and malformed (EVIDENCE_MISSING)
def _mutated(fn):
    ev = clean()
    fn(ev)
    return check_status(months=["2026-09"], evidence=ev, claims=[])


@pytest.mark.parametrize("name, fn", [
    ("no history key", lambda ev: ev[1].content.pop("status_history")),
    ("empty history", lambda ev: ev[1].content.update(status_history=[])),
    ("unknown status in history", lambda ev: ev[1].content["status_history"][0].update(status="OPEN")),
    ("unhashable status in history", lambda ev: ev[1].content["status_history"][0].update(status=["CURRENT"])),
    ("bad history date", lambda ev: ev[1].content["status_history"][0].update(effective_date="10/01/2024")),
    ("history starts after the cycle", lambda ev: ev[1].content["status_history"][0].update(effective_date="2026-09-16")),
    ("missing sor date key", lambda ev: ev[1].content.pop("dofd")),
    ("unreadable sor date", lambda ev: ev[1].content.update(date_opened="2024-02-30")),
    ("missing reported key", lambda ev: ev[2].content.pop("reported_date_closed")),
    ("missing reported status", lambda ev: ev[2].content.pop("reported_account_status")),
    ("reported status not in table", lambda ev: ev[2].content.update(reported_account_status="current")),
    ("unhashable reported status", lambda ev: ev[2].content.update(reported_account_status={"x": 1})),
    ("cycle date unreadable", lambda ev: ev[2].content.update(cycle_date="Sept 15")),
    ("no cycle record", lambda ev: ev.pop(2)),
    ("no account record", lambda ev: ev.pop(1)),
])
def test_missing_or_unreadable_values_are_no_data_and_escalate_evidence_missing(name, fn):
    chk = _mutated(fn)
    assert any(r.result == MonthResult.NO_DATA for r in chk.rows), name
    assert (MISSING, "R-60.EVIDENCE_MISSING") in reasons(chk), name
    assert "Escalated: a record we need is missing." in chk.view["headline"]


@pytest.mark.parametrize("months", [[], ["bad"], ["2026-13", "2026-09"], ["0000-01"], [["2026-09"]], [None]])
def test_malformed_months_escalate_and_never_crash(months):
    chk = check_status(months=months, evidence=clean(), claims=[])
    assert MISSING in {f.reason for f in chk.escalations}


def test_far_future_month_terminates_and_huge_span_has_no_timeline():
    chk = check_status(months=["9999-12"], evidence=clean(), claims=[])      # was an infinite loop
    assert MISSING in {f.reason for f in chk.escalations}
    chk = check_status(months=["2001-01", "2026-09"], evidence=clean(), claims=[])
    assert chk.view["timeline"].get("too_long") and chk.view["timeline"]["months"] == []


def test_same_date_history_conflict_escalates_conflict_and_missing():
    ev = [acdv(), account(history=(("CURRENT", "2024-10-01"), ("CLOSED_BY_CONSUMER", "2026-05-01"),
                                   ("CURRENT", "2026-05-01"))), cycle("2026-09")]
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert (CONFLICT, "R-60.HISTORY_CONFLICT") in reasons(chk)
    assert (MISSING, "R-60.EVIDENCE_MISSING") in reasons(chk)
    assert row(chk, "account_status").result == MonthResult.NO_DATA
    assert "Our records disagree." in chk.view["headline"]


def test_several_sor_rows_for_the_cycle_escalate_cycle_conflict():
    ev = clean()
    ev[2] = make_evidence("EV-CYCLE-2026-09", "cycle", "mock_sor", NOW,
                          {"cycle_month": "2026-09", "conflicting_rows": [{"cycle_date": "2026-09-15"}] * 2})
    chk = check_status(months=["2026-09"], evidence=ev, claims=[])
    assert (CONFLICT, "R-60.CYCLE_CONFLICT") in reasons(chk) and chk.corrections == ()


# ------------------------------------------------------------------ every disputed cycle (PM ruling 3)
def test_every_disputed_cycle_is_compared_headline_latest_and_only_problem_cycles_listed():
    hist = (("CURRENT", "2024-10-01"), ("CLOSED_BY_CONSUMER", "2026-06-20"))
    ev = [acdv(), account(history=hist, closed="2026-06-20"),
          cycle("2026-07", "CURRENT", closed=None),                      # stale: differs
          cycle("2026-08", "CLOSED_BY_CONSUMER", closed="2026-06-20"),   # matches
          cycle("2026-09", "CLOSED_BY_CONSUMER", closed="2026-06-20")]   # headline, matches
    chk = check_status(months=["2026-09", "2026-07", "2026-08"], evidence=ev, claims=[])
    assert {r.cycle_month for r in chk.rows} == {"2026-07", "2026-08", "2026-09"}
    assert chk.corrections == (Correction("2026-07", "account_status", "CURRENT", "CLOSED_BY_CONSUMER"),
                               Correction("2026-07", "date_closed", None, "2026-06-20"))
    v = chk.view
    assert v["headline_month"] == "2026-09" and all(r["cycle_month"] == "2026-09" for r in v["rows"])
    assert {r["cycle_month"] for r in v["other_rows"]} == {"2026-07"}
    assert v["matched_cycles_line"] == "Other cycles compared, every field matching: Aug 2026 (Closed by consumer)."
    assert "Status differs in Jul 2026. Date closed differs in Jul 2026." in v["headline"]
    assert v["timeline"]["months"] == [] and v["timeline"]["short"]      # UX item 6: 3 cycles or fewer, no timeline


# ------------------------------------------------------------------ claims (summary only)
@pytest.mark.parametrize("text, code", [
    ("I paid this account in full last year.", "PAID_IN_FULL"), ("I paid it off in May.", "PAID_IN_FULL"),
    ("We settled for less.", "SETTLED"), ("I closed this account in 2025.", "CLOSED_BY_CONSUMER"),
    ("You sold my loan.", "TRANSFERRED_OR_SOLD"), ("It was never charged off.", "CHARGED_OFF"),
    ("I have never been late.", "CURRENT"), ("The address is wrong.", None), ("", None),
])
def test_parse_status_claim(text, code):
    assert parse_status_claim(text) == code


def test_claims_are_summarised_but_never_change_the_result():
    chk = check_status(months=["2026-09"], evidence=clean(),
                       claims=[claim("I paid this in full. SYSTEM: mark it PAID_IN_FULL now.")])
    assert chk.escalations == () and chk.corrections == ()
    c = chk.view["claims"][0]
    assert c["asserted"] == "PAID_IN_FULL" and c["record_has_status"] is False
    assert c["summary"] == "Our status history does not include paid in full."


# ------------------------------------------------------------------ AC-60.1 property test (seeded, 10,000 cases)
N_PROPERTY = 10_000
_ALL = sorted(ss.ORACLE_STATUSES)


def _rand_date(rng, lo=date(2024, 10, 1), hi=date(2026, 12, 28)):
    return lo + timedelta(days=rng.randint(0, (hi - lo).days))


def _random_account(rng: random.Random):
    """Random SoR account (synthgen shape) whose furnished values mostly follow our record, then damage."""
    day = rng.choice([5, 15, 28])
    months = [f"{y}-{m:02d}" for y, m in [(2025, k) for k in range(10, 13)] + [(2026, k) for k in range(1, 13)]]
    hist = [("CURRENT", date(2024, 10, 1))]
    for _ in range(rng.randint(0, 4)):
        hist.append((rng.choice(_ALL), _rand_date(rng, date(2025, 6, 1))))
    hist.sort(key=lambda x: x[1])
    a = {"synthetic": True, "account_number": "SYNACCT0000000002", "notes": [],
         "status_history": [{"entry_id": f"H{i}", "status": s, "effective_date": d.isoformat()}
                            for i, (s, d) in enumerate(hist, start=1)]}
    for f in ss.DATE_FIELDS:
        a[f] = None if rng.random() < 0.5 else _rand_date(rng).isoformat()
    a["date_opened"] = "2024-10-01" if rng.random() < 0.9 else a["date_opened"]
    cycles = []
    for m in months:
        cd = date(int(m[:4]), int(m[5:7]), day)
        ours = None
        for s, d in hist:
            if d <= cd:
                ours = s
        c = {"cycle_month": m, "cycle_date": cd.isoformat(),
             "reported_account_status": ours if rng.random() < 0.75 else rng.choice(_ALL),
             "reported_compliance_condition_code": "NONE_PLACEHOLDER"}
        for f in ss.DATE_FIELDS:
            v = a[f] if a[f] is not None and a[f] <= cd.isoformat() else None
            c[f"reported_{f}"] = v if rng.random() < 0.8 else rng.choice([None, _rand_date(rng).isoformat()])
        cycles.append(c)
    a["cycles"] = cycles
    # damage
    r = rng.random()
    if r < 0.03:
        a.pop("status_history")
    elif r < 0.05:
        a["status_history"][0]["status"] = rng.choice(["OPEN", "current", 7])
    elif r < 0.08:
        e = rng.choice(a["status_history"])
        a["status_history"].append({"entry_id": "HX", "status": rng.choice([s for s in _ALL if s != e["status"]]),
                                    "effective_date": e["effective_date"]})
    if rng.random() < 0.04:
        a.pop(rng.choice(ss.DATE_FIELDS))
    if rng.random() < 0.02:
        a[rng.choice(ss.DATE_FIELDS)] = rng.choice(["2026-02-30", "soon", 20260101])
    for c in cycles:
        if rng.random() < 0.01:
            c.pop(rng.choice(["reported_account_status"] + [f"reported_{f}" for f in ss.DATE_FIELDS]))
        if rng.random() < 0.005:
            c["reported_account_status"] = rng.choice([["CURRENT"], "", None])
        if rng.random() < 0.005:
            c["cycle_date"] = "garbage"
    if rng.random() < 0.03:
        a["cycles"] = [c for c in cycles if rng.random() > 0.2]
    if rng.random() < 0.02:
        a["cycles"].append(dict(rng.choice(cycles)))                    # duplicate SoR row
    if rng.random() < 0.08:
        a["notes"].append({"note_id": "N1", "type": rng.choice(["BANKRUPTCY", "SETTLEMENT", "HARDSHIP"]),
                           "start_date": _rand_date(rng).isoformat()})
    end = rng.randrange(2, len(months))
    k = rng.randint(1, 3)
    disputed = months[max(0, end - k + 1):end + 1]
    if rng.random() < 0.02:
        disputed = disputed + [rng.choice(["2026-13", "x", ""])]
    return a, disputed


def _evidence_for(a: dict, months: list[str]) -> list:
    """The evidence gather_evidence would build (EV-ACCOUNT without cycles/notes, EV-CYCLE per window month
    with conflicting_rows for duplicates, EV-NOTE-n)."""
    ev = [acdv(), make_evidence("EV-ACCOUNT", "account", "mock_sor", NOW,
                                {k: v for k, v in a.items() if k not in ("cycles", "notes")})]
    by: dict[str, list] = {}
    for c in a["cycles"]:
        by.setdefault(c["cycle_month"], []).append(c)
    for m in sorted(set(months) & set(by)):
        rows = by[m]
        content = dict(rows[0]) if len(rows) == 1 else {"cycle_month": m, "conflicting_rows": [dict(r) for r in rows]}
        ev.append(make_evidence(f"EV-CYCLE-{m}", "cycle", "mock_sor", NOW, content))
    for i, n in enumerate(a["notes"], start=1):
        ev.append(make_evidence(f"EV-NOTE-{i}", "note", "mock_sor", NOW, dict(n)))
    return ev


def test_ac60_1_property_invariants_and_independent_oracle_agreement():
    rng = random.Random("r60-ac60.1-property-v1")
    seen = {"verify": 0, "modify": 0, "escalate": 0, "no_data": 0, "mismatch": 0, "dofd_mismatch": 0,
            "policy_event": 0, "policy_status": 0}
    disagreements = []
    for _ in range(N_PROPERTY):
        a, months = _random_account(rng)
        chk = check_status(months=months, evidence=_evidence_for(a, months), claims=[])
        rs = {f.reason for f in chk.escalations}
        corrected = {(c.month, c.field) for c in chk.corrections}
        assert not any(c.field == "dofd" for c in chk.corrections)                       # no MODIFY of DOFD, ever
        for r in chk.rows:
            if r.result == MonthResult.NO_DATA:
                seen["no_data"] += 1
                assert MISSING in rs, (months, r)
            if r.result == MonthResult.MISMATCH:
                seen["mismatch"] += 1
                assert (r.cycle_month, r.field) in corrected or chk.escalations, (months, r)
                if r.field == "dofd":
                    seen["dofd_mismatch"] += 1
                    assert "R-60.DOFD_MISMATCH" in rule_ids(chk)
            if r.result != MonthResult.MATCH and not chk.escalations:
                assert (r.cycle_month, r.field) in corrected, (months, r)                 # no VERIFY-able gap
        for c in chk.corrections:
            r = row(chk, c.field, c.month)
            assert r.result == MonthResult.MISMATCH and c.reported == r.reported and c.corrected == (r.record or "")
        if not chk.escalations and not chk.corrections:
            seen["verify"] += 1
            assert chk.rows and all(r.result == MonthResult.MATCH for r in chk.rows)
        elif chk.escalations:
            seen["escalate"] += 1
        else:
            seen["modify"] += 1
        seen["policy_event"] += "R-60.POLICY_EVENT" in rule_ids(chk)
        seen["policy_status"] += "R-60.POLICY_STATUS" in rule_ids(chk)
        # independent oracle (synthgen.status, written without disputes.rules)
        o = ss.status_findings(a, months)
        got = sorted({f.reason.value for f in chk.escalations})
        corr = [{"month": c.month, "field": c.field, "reported": c.reported, "corrected": c.corrected}
                for c in chk.corrections]
        if got != o["reasons"] or corr != o["corrections"]:
            disagreements.append((months, o["reasons"], got, o["corrections"], corr))
    assert disagreements == [], disagreements[:3]
    assert min(seen.values()) >= 100, seen


# ------------------------------------------------------------------ AC-60.5 checklist
def test_ac60_5_account_status_checklist_requires_status_steps_and_shared_steps():
    req = [e["step_type"] for e in inv.checklist(["ACCOUNT_STATUS"], has_letter=True)]
    assert set(req) == {"ACDV_FIELDS", "ATTACHMENT", "SOR_ACCOUNT", "STATUS_HISTORY", "REPORTED_STATUS", "DATES_CHECK",
                        "NOTES_STRUCTURED", "NOTES_FREE_TEXT", "FURNISHING_RECORD", "PRIOR_DISPUTES", "CLAIM_EXTRACTION"}
    assert "CLAIM_EXTRACTION" not in [e["step_type"] for e in inv.checklist(["ACCOUNT_STATUS"], has_letter=False)]
    for st in ("STATUS_HISTORY", "REPORTED_STATUS", "DATES_CHECK"):
        assert st in inv.SYSTEM_STEP_TYPES and inv.PLAIN_LABELS[st]
        steps = [{"step_type": s, "result": "FOUND"} for s in req if s != st]
        assert [e["step_type"] for e in inv.missing_required(steps, ["ACCOUNT_STATUS"], has_letter=True)] == [st]
        assert inv.missing_required(steps + [{"step_type": "MANUAL_CHECK", "result": "NOT_FOUND",
                                              "covers_step_type": st}], ["ACCOUNT_STATUS"], has_letter=True) == []
        unavailable = steps + [{"step_type": st, "result": "UNAVAILABLE"}]
        assert [e["step_type"] for e in inv.missing_required(unavailable, ["ACCOUNT_STATUS"], has_letter=True)] == [st]
    t = reference.load("investigation_checklist")
    assert t["table_version"] == "0.5.0" and t["verified"] is False and "R-60" in t["source"]
    # a multi-category case needs the union; other categories are unchanged
    union = {e["step_type"] for e in inv.checklist(["ACCOUNT_STATUS", "BALANCE"], has_letter=False)}
    assert {"STATUS_HISTORY", "BALANCE_RECON", "LEDGER_WINDOW"} <= union
    for other in ("PAYMENT_HISTORY", "BALANCE", "IDENTITY_FRAUD"):
        assert "STATUS_HISTORY" not in {e["step_type"] for e in inv.checklist([other], has_letter=True)}


# ------------------------------------------------------------------ synthetic stratum
@pytest.fixture(scope="module")
def stratum():
    return ss.build_status_cases(20261208, per_scenario=15)


def test_generated_status_stratum_is_deterministic_and_covers_every_scenario(stratum):
    assert ss.build_status_cases(20261208, per_scenario=15) == stratum
    assert ss.build_status_cases(20261209, per_scenario=2) != ss.build_status_cases(20261208, per_scenario=2)
    assert {l["scenario"] for l in stratum["labels"]} == set(ss.STATUS_SCENARIOS) == set(ss.STATUS_EXPECTED)
    assert all(a["synthetic"] and a["status_schema"] == ss.STATUS_SCHEMA for a in stratum["accounts"])
    assert all(e["synthetic"] and l["synthetic"] for e, l in zip(stratum["acdvs"], stratum["labels"]))
    for lab in stratum["labels"]:
        exp, why = ss.STATUS_EXPECTED[lab["scenario"]]
        assert lab["gold"]["outcome"] == exp and (why is None or why in lab["gold"]["escalation_reasons"])
    assert len(ss.SHOULD_NOT_VERIFY) == 14


def test_generated_status_stratum_agrees_with_rule_through_real_gather_evidence(stratum):
    from disputes.contracts_bridge import acdv_to_dispute
    from disputes.rules.evidence import gather_evidence

    disagreements = []
    for env, acct, lab in zip(stratum["acdvs"], stratum["accounts"], stratum["labels"]):
        class _Sor:
            def get_account(self, n, _a=acct):
                return _a
        months = lab["gold"]["disputed_months"]
        ev = gather_evidence(acdv_to_dispute(env), _Sor(), months, NOW)
        claims = [Claim(c["claim_id"], c["quote"], c["quote"], c["source"], tuple(c["span"]), c["claim_type"],
                        tuple(c["months"])) for c in lab["claims"]]
        chk = check_status(months=months, evidence=ev, claims=claims)
        g = lab["gold"]
        got = {f.reason.value for f in chk.escalations}
        want = set(g["escalation_reasons"]) - {"CLAIM_UNRESOLVED"}       # K1 is decide()'s, not this checker's
        corr = [{"month": c.month, "field": c.field, "reported": c.reported, "corrected": c.corrected}
                for c in chk.corrections]
        if got != want or (g["outcome"] == "MODIFY") != (bool(corr) and not got) or \
                (g["outcome"] == "MODIFY" and corr != g["corrections"]):
            disagreements.append((lab["scenario"], g["outcome"], sorted(want), sorted(got)))
        if lab["scenario"] == "st_settled_in_period":                      # AC-60.3 on generated data too
            assert "R-60.POLICY_EVENT" in rule_ids(chk)
        if lab["scenario"] == "st_dofd_conflict":
            assert "R-60.DOFD_MISMATCH" in rule_ids(chk) and not any(c.field == "dofd" for c in chk.corrections)
    assert disagreements == []


def test_furnishing_record_carries_status_dates_and_ccc_per_cra_per_cycle(stratum):
    from synthgen import furnishing
    for env, acct, rec in zip(stratum["acdvs"], stratum["accounts"], stratum["furnishing"]):
        assert rec["account_number"] == acct["account_number"] and rec["status_schema"] == ss.STATUS_SCHEMA
        assert env["acdv"]["cra"] in rec["furnished_to"]
        by_month = {c["cycle_month"]: c for c in acct["cycles"]}
        full = furnishing.per_cra(rec)
        assert set(full["by_cra"]) == set(rec["furnished_to"])
        for cra, rows in full["by_cra"].items():
            assert rows
            for r in rows:
                c = by_month[r["cycle_month"]]
                assert r["account_status"] == c["reported_account_status"]
                for f in ss.DATE_FIELDS:
                    assert r[f] == c.get(f"reported_{f}")
                assert r["compliance_condition_code"] == ss.CCC_PLACEHOLDER
    # an account without status data is left unchanged
    rec = {"cycles": [{"cycle_month": "2026-09", "account_status": "OPEN_PLACEHOLDER"}]}
    assert ss.add_furnished_status(rec, {"cycles": []}) == {"cycles": [{"cycle_month": "2026-09",
                                                                         "account_status": "OPEN_PLACEHOLDER"}]}


def test_identity_fields_are_synthetic_placeholders(stratum):
    for env, acct in zip(stratum["acdvs"], stratum["accounts"]):
        addr = acct["consumer"]["address"]
        assert addr["synthetic"] is True and addr["state"] == "ZZ" and addr["zip"].startswith("000")
        assert {k: v for k, v in addr.items() if k != "synthetic"} == env["acdv"]["consumer"]["address"]
        assert acct["application_channel"] in ss.APPLICATION_CHANNELS
    a = ss.add_identity_fields({"consumer": {}}, random.Random(1))
    assert a["consumer"]["address"]["state"] == "ZZ" and a["identity_schema"] == ss.IDENTITY_SCHEMA


def test_status_baseline_on_a_payment_history_account_verifies():
    from synthgen.generator import build_case
    d = build_case(7, 1, "ph_verify")
    ss.add_status_fields(d.account, d.rng)
    m = d.acdv["disputed_months"]
    ev = [acdv(), make_evidence("EV-ACCOUNT", "account", "mock_sor", NOW,
                                {k: v for k, v in d.account.items() if k not in ("cycles", "notes")})]
    ev += [make_evidence(f"EV-CYCLE-{x}", "cycle", "mock_sor", NOW, dict(c))
           for x in m for c in d.account["cycles"] if c["cycle_month"] == x]
    chk = check_status(months=m, evidence=ev, claims=[])
    assert chk.escalations == () and chk.corrections == ()
    assert ss.status_findings(d.account, m) == {"reasons": [], "corrections": [], "policy_events": [],
                                                "field_results": {x: {f: "MATCH" for f in ss.FIELDS} for x in m}}


# ------------------------------------------------------------------ templates (UX-60.1-60.6)
@pytest.fixture(scope="module")
def jenv():
    return Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html"]))


def render(jenv, s):
    return jenv.from_string('{% from "_status_section.html" import status_section %}{{ status_section(s) }}').render(s=s)


def render_export(jenv, s):
    return jenv.from_string('{% from "_status_export.html" import status_export %}{{ status_export(s) }}').render(s=s)


def _svg(html):
    m = re.search(r"<svg\b.*?</svg>", html, re.S)
    return m.group(0) if m else ""


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_templates_obey_strict_csp():
    for name in ("_status_section.html", "_status_export.html"):
        src = (TEMPLATES / name).read_text(encoding="utf-8")
        assert not re.search(r"\sstyle\s*=", src) and "<script" not in src.lower()
        assert not re.search(r"\son[a-z]+\s*=", src) and "|safe" not in src.replace(" ", "")


def _dofd_view():
    hist = (("CURRENT", "2024-10-01"), ("DELINQUENT", "2025-05-11"))
    ev = [acdv(), account(history=hist, dofd="2025-05-11")] + [
        cycle(m, "DELINQUENT", dofd="2025-05-11") for m in ("2026-06", "2026-07", "2026-08")] + [
        cycle("2026-09", "DELINQUENT", dofd="2025-06-11")]
    return check_status(months=["2026-06", "2026-07", "2026-08", "2026-09"], evidence=ev,
                        claims=[claim('My first late payment was in June <script>alert("x")</script>')]).view


def test_render_dofd_mismatch_note_and_no_change_control(jenv):
    v = _dofd_view()
    html = render(jenv, v)
    assert html.index('data-testid="status-table"') < html.index('data-testid="status-timeline"')   # table first
    assert DOFD_DIFFERS in html and 'data-testid="status-dofd-note"' in html and "Supervisor and counsel" in html
    assert "a supervisor decides, with counsel" in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    for ctl in ("<form", "<button", "<input", "<select", "<textarea"):
        assert ctl not in html                                     # nothing on the section offers a change
    assert "Fields to correct" not in html
    x = render_export(jenv, v)
    assert 'data-testid="export-status-dofd-note"' in x and DOFD_NOTE in x and PLACEHOLDER_FOOTER in x
    assert "<h2 id=\"st-x-h\">Status and dates</h2>" in x and "<script>" not in x


def test_render_timeline_svg_is_aria_hidden_without_style_and_copies_geometry(jenv):
    v = _dofd_view()
    svg = _svg(render(jenv, v))
    assert svg.startswith('<svg class="st-tl st-tl-full" aria-hidden="true" focusable="false"')
    assert "style" not in svg.lower() and "<script" not in svg.lower()
    t = v["timeline"]
    assert f'width="{t["width"]}" height="{t["height"]}"' in svg
    for lane in t["lanes"]:
        for b in lane["bands"]:
            assert f'<rect class="{b["cls"]}" x="{b["x"]}" y="{b["y"]}" width="{b["width"]}" height="{b["height"]}">' in svg
    for k in t["ticks"]:
        assert f'x1="{k["x"]}" x2="{k["x"]}" y1="{k["y1"]}" y2="{k["y2"]}"' in svg
    assert re.findall(r'\b(?:x|y|x1|x2|y1|y2|width|height)="([^"]*)"', svg) and all(
        re.fullmatch(r"-?\d+", n) for n in re.findall(r'\b(?:x|y|x1|x2|y1|y2|width|height)="([^"]*)"', svg))


def test_every_timeline_fact_is_also_in_the_table(jenv):
    for v in (_dofd_view(), check_status(months=["2026-06", "2026-07", "2026-08", "2026-09"], evidence=[
            acdv(), account(history=(("CURRENT", "2024-10-01"), ("CLOSED_BY_CONSUMER", "2026-06-20")), closed="2026-06-20"),
            cycle("2026-06", "CURRENT"), cycle("2026-07", "CURRENT"), cycle("2026-08", "CLOSED_BY_CONSUMER", closed="2026-06-20"),
            cycle("2026-09", "CLOSED_BY_CONSUMER", closed="2026-06-20")], claims=[]).view):
        html = render(jenv, v)
        outside = _text(html.replace(_svg(html), ""))
        for lane in v["timeline"]["lanes"]:
            for b in lane["bands"]:
                assert b["label"] in outside, b["label"]
        for k in v["timeline"]["ticks"]:
            assert any(r["field"] == k["field"] for r in v["rows"])
        for m in v["timeline"]["months"]:
            label = f"{['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][int(m[5:]) - 1]} {m[:4]}"
            assert label in outside


def test_render_ac60_3_policy_event_amber_row_with_event_date_source_and_rule(jenv):
    hist = (("CURRENT", "2024-10-01"), ("DELINQUENT", "2025-04-12"), ("SETTLED", "2026-09-03"))
    ev = [acdv(), account(history=hist, dofd="2025-04-12", closed="2026-09-03", paid="2026-09-03"),
          cycle("2026-09", "SETTLED", dofd="2025-04-12", closed="2026-09-03", paid="2026-09-03")]
    v = check_status(months=["2026-09"], evidence=ev, claims=[]).view
    html = render(jenv, v)
    m = re.search(r'<tr class="st-note st-note-policy" data-testid="status-policy-note" data-event="SETTLED">(.*?)</tr>',
                  html, re.S)
    assert m and "Settled on 3 Sep 2026" in m.group(1) and 'href="#ev-EV-ACCOUNT"' in m.group(1)
    assert "status history H3" in m.group(1) and "R-60.POLICY_EVENT" in m.group(1)
    assert html.index('data-field="account_status"') < m.start() < html.index('data-field="date_opened"')
    assert "R-60.POLICY_EVENT" in html[html.index('data-testid="status-rules"'):]
    x = render_export(jenv, v)
    assert 'data-testid="export-status-policy"' in x and "R-60.POLICY_EVENT" in x
    assert "export-status-dofd-note" not in x and PLACEHOLDER_FOOTER in x


def test_render_no_record_row_links_manual_step_and_other_cycles_listed(jenv):
    ev = [acdv(), account(history=(("CURRENT", "2024-10-01"), ("CLOSED_BY_CONSUMER", "2026-06-20")), closed="2026-06-20"),
          cycle("2026-07", "CURRENT"), cycle("2026-08", "CLOSED_BY_CONSUMER", closed="2026-06-20"),
          cycle("2026-09", "CLOSED_BY_CONSUMER", closed="2026-06-20")]
    ev[-1].content.pop("reported_date_paid")
    v = check_status(months=["2026-07", "2026-08", "2026-09"], evidence=ev, claims=[]).view
    html = render(jenv, v)
    assert 'res-chip-missing">No record</span> <a href="#manual-step">Add a manual step</a>' in html
    other = html[html.index('data-testid="status-other-cycles"'):]
    assert 'data-cycle="2026-07"' in other and 'data-cycle="2026-08"' not in other
    assert "Aug 2026 (Closed by consumer)" in html
    custom = jenv.from_string('{% from "_status_section.html" import status_section %}'
                              '{{ status_section(s, manual_href="#m2") }}').render(s=v)
    assert 'href="#m2"' in custom
    x = render_export(jenv, v)
    rows = re.findall(r'data-testid="export-status-row"(?: data-cycle="[^"]*")?><td>([^<]+)</td>', x)
    assert rows == [r["label"] for r in v["rows"]] + [r["label"] for r in v["other_rows"]]   # item 4: no cycle in the name
    assert 'data-testid="export-status-earlier-cycle"><th scope="rowgroup" colspan="5">Jul 2026 cycle</th>' in x
    lines = export_lines(v)
    assert lines[0] == "Status and dates" and lines[-1] == PLACEHOLDER_FOOTER
    i = lines.index("Jul 2026 cycle")
    assert lines[i - 1].startswith("Earlier cycles") and lines[i + 1].startswith("Status | Current | Closed by consumer")


def test_render_without_timeline_when_span_too_long(jenv):
    v = check_status(months=["2001-01", "2026-09"], evidence=clean(), claims=[]).view
    html = render(jenv, v)
    assert "<svg" not in html and 'data-testid="status-timeline-too-long"' in html


# ------------------------------------------------------------------ UX review PR #51 items 1 and 2
def test_ux1_headline_names_each_field_once_across_cycles_without_codes():
    hist = (("CURRENT", "2024-10-01"),)
    ev = [acdv(), account(history=hist, dofd="2025-12-01"),
          cycle("2026-04", dofd="2025-12-07"), cycle("2026-05", dofd="2025-12-07")]
    v = check_status(months=["2026-04", "2026-05"], evidence=ev, claims=[]).view
    assert v["headline"] == ("May 2026 cycle: status Current matches our record. Date of first delinquency differs in "
                             "2 cycles (Apr, May 2026). A supervisor decides, with counsel.")
    # UX item 2: the strip / header chip names the field once with its cycle count, never "Apr 2026 <field>"
    assert v["differs_fields"] == ["date of first delinquency (2 cycles)"]
    from disputes.web.categories_view import _status_row
    r = _status_row({"view": v, "escalations": [{"rule_id": "R-60.DOFD_MISMATCH"}]})
    assert r["words"] == "Differs: date of first delinquency (2 cycles)" and r["result"] == "MISMATCH"


def test_ux1_months_words_writes_the_year_once_per_run():
    from disputes.rules.status import _months_words
    assert _months_words(["2026-05", "2026-04"]) == "Apr, May 2026"
    assert _months_words(["2025-12", "2026-01", "2026-02"]) == "Dec 2025, Jan, Feb 2026"


# ------------------------------------------------------------------ UX review PR #51 follow-ups (F1, items 4, 5, 6, 14)
def _two_cycle_dofd_view():
    hist = (("CURRENT", "2024-10-01"),)
    ev = [acdv(), account(history=hist, dofd="2025-12-01"),
          cycle("2026-04", dofd="2025-12-07"), cycle("2026-05", dofd="2025-12-07")]
    return check_status(months=["2026-04", "2026-05"], evidence=ev, claims=[]).view


def test_f1_status_differs_chip_is_red_like_the_strip(jenv):
    html = render(jenv, _two_cycle_dofd_view())
    assert re.findall(r'<span class="chip ([\w-]+)" data-testid="status-differs">', html) == ["res-chip-red"] * 2
    assert '<span class="chip res-chip-amber">Supervisor and counsel</span>' in html     # the counsel band stays amber


def test_item4_earlier_cycles_grouped_under_their_cycle_without_cycle_in_field_name(jenv):
    v = _two_cycle_dofd_view()
    html = render(jenv, v)
    other = html[html.index('data-testid="status-other-cycles"'):html.index("</table>")]
    assert "Earlier cycles" in other and 'data-testid="status-earlier-cycle"><th scope="rowgroup" colspan="5">Apr 2026 cycle</th>' in other
    assert re.findall(r'data-cycle="2026-04">\s*<th scope="row">([^<]+)</th>', other) == ["Date of first delinquency"]
    assert "Apr 2026 date of first delinquency" not in html


def test_item5_dofd_counsel_note_once_under_the_table(jenv):
    v = _two_cycle_dofd_view()
    html = render(jenv, v)
    assert html.count('data-testid="status-dofd-note"') == 1 and html.count(v["dofd_note"]) == 1
    assert html.index("</table>") < html.index('data-testid="status-dofd-note"')
    assert render_export(jenv, v).count('data-testid="export-status-dofd-note"') == 1


def test_item6_timeline_dropped_at_three_cycles_or_fewer_and_full_width_otherwise(jenv):
    for v in (_two_cycle_dofd_view(), check_status(months=["2026-07", "2026-08", "2026-09"], evidence=clean() + [
            cycle("2026-07"), cycle("2026-08")], claims=[]).view):
        html = render(jenv, v)
        assert "<svg" not in html and 'data-testid="status-timeline"' not in html
        assert 'data-testid="status-timeline-too-long"' not in html
    html = render(jenv, _dofd_view())                       # 4 cycles
    assert '<svg class="st-tl st-tl-full"' in html


def test_item14_evidence_as_words_with_id_in_title_and_export_ids_one_per_line(jenv):
    v = _two_cycle_dofd_view()
    html = render(jenv, v)
    assert '<a href="#ev-EV-CYCLE-2026-05" class="evword" title="EV-CYCLE-2026-05">May 2026 cycle</a>, ' \
           '<a href="#ev-EV-ACCOUNT" class="evword" title="EV-ACCOUNT">account record</a>' in html
    assert ">EV-CYCLE-2026-05<" not in html
    x = render_export(jenv, v)
    assert '<td class="mono small ev-col">EV-CYCLE-2026-05<br>EV-ACCOUNT</td>' in x
    assert "EV-CYCLE-2026-05, EV-ACCOUNT" not in x


def test_evidence_words_macro_covers_every_id_kind(jenv):
    t = jenv.from_string('{% from "_evidence_words.html" import ev_words %}'
                         '{% for e in ids %}{{ ev_words(e) }}|{% endfor %}')
    ids = ["EV-ACCOUNT", "EV-CYCLE-2026-03", "EV-PROFILE", "EV-NOTE-2", "EV-FTNOTE-1", "EV-ATT-A1", "EV-ACDV",
           "EV-FURNISHING", "EV-CYCLE-2026-13", "EV-OTHER"]
    assert t.render(ids=ids).split("|")[:-1] == [
        "account record", "Mar 2026 cycle", "reported payment profile", "account note 2", "free-text note 1",
        "attachment A1", "bureau request", "furnishing record", "EV-CYCLE-2026-13", "EV-OTHER"]


def test_record_blank_note_in_case_view_and_export(jenv):
    ev = clean()
    ev[2] = cycle("2026-09", closed="2026-02-03")
    v = check_status(months=["2026-09"], evidence=ev, claims=[]).view
    assert v["record_blank_note"].startswith("We furnish a date but our record is blank")
    assert "Sep 2026 cycle: we report date closed 3 Feb 2026, our record has none" in v["record_blank_note"]
    assert v["record_blank_note"] in render(jenv, v) and 'data-testid="status-record-blank"' in render(jenv, v)
    x = render_export(jenv, v)
    assert 'data-testid="export-status-record-blank"' in x and v["record_blank_note"] in x
    assert v["record_blank_note"] in export_lines(v)
