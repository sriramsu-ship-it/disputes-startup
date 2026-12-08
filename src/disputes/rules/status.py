"""R-60 account status investigation (category ACCOUNT_STATUS). OWNER: rules agent. Pure and deterministic.

`check_status` compares, for EVERY disputed cycle (PM ruling 3, 2026-12-06), the furnished account status
and dates with our system-of-record (SoR) values as of that cycle's date, and looks for policy-heavy events.
It returns a CategoryCheck (contract: `disputes.rules.categories`); `outcome.decide` turns it into the outcome.

Data (synthetic SoR; `synthgen.status` writes it). Dates are ISO strings "YYYY-MM-DD"; null = blank.
  EV-ACCOUNT    status_history : [{entry_id, status, effective_date}] (status from account_status_map)
                date_opened, date_closed, dofd, date_paid : our record. The KEY must be present; a null
                value means "not applicable" (e.g. never closed). A missing key is NO_DATA.
  EV-CYCLE-<m>  cycle_date; reported_account_status, reported_date_opened, reported_date_closed,
                reported_dofd, reported_date_paid (as furnished for that cycle; null = furnished blank;
                missing key = NO_DATA); reported_compliance_condition_code (placeholder, not compared).
  EV-NOTE-<n>   structured notes; type BANKRUPTCY or SETTLEMENT (account_status_map kind NOTE) is a
                policy event whatever its date.

"As of the cycle": SoR status = the last history entry with effective_date <= cycle_date. A SoR date later
than the cycle date counts as blank for that cycle (the event had not happened yet; synthetic assumption,
not a Metro 2 rule).

Rules (rule IDs recorded by decide() as RuleFirings):
  R-60.EVIDENCE_MISSING   any compared field NO_DATA (cycle or value missing or unreadable, status not in
                          the table, no status in our history on or before the cycle, malformed or missing
                          disputed month)                                          -> EVIDENCE_MISSING
  R-60.CYCLE_CONFLICT     several SoR rows for a disputed cycle                    -> EVIDENCE_CONFLICT
  R-60.HISTORY_CONFLICT   two history entries on one date with different statuses -> EVIDENCE_CONFLICT
                          (the history is then unusable: status rows are NO_DATA)
  R-60.DOFD_MISMATCH      any DOFD MISMATCH; NEVER a Correction for dofd          -> EVIDENCE_CONFLICT
  R-60.POLICY_EVENT       a SoR status change inside the disputed period into SETTLED or
                          TRANSFERRED_OR_SOLD, or CHARGED_OFF -> PAID_IN_FULL; or any BANKRUPTCY /
                          SETTLEMENT structured note                               -> EVIDENCE_CONFLICT
  R-60.POLICY_STATUS      a status MISMATCH where either value is policy-heavy (settled, charged off,
                          transferred or sold): escalated, never corrected (PM ruling 2026-12-08 (4))
                                                                                   -> EVIDENCE_CONFLICT
  other MISMATCH          Correction(cycle_month, "account_status"|"date_opened"|"date_closed"|"date_paid",
                          reported, sor). We report blank and our record has a date: corrected to it.
  R-60.RECORD_BLANK       (UX review PR #51 item 3; PM ruling 2026-12-08: escalate, never blank, no deletion) we
                          furnish a date and our record has none (null, or a date after the cycle) -> NO_DATA
                          "No record" -> EVIDENCE_MISSING under its own rule ID, never a correction to blank.
                          For dofd R-60.DOFD_MISMATCH also fires (supervisor with counsel).
Invariants (AC-60.1, property-tested): every NO_DATA row comes with EVIDENCE_MISSING; every MISMATCH row
has a correction or an escalation; no Correction ever has field "dofd".

Disputed period (for policy events) = first day of the earliest valid disputed month .. last day of the
latest one. Claims about status ("paid in full", "I closed it") are summarised in the view only; decide()'s
claim rules (K1) handle them. Claim text is data: only regex-matched, never executed or used to pick a value.
"""
from __future__ import annotations

import re
from calendar import monthrange
from datetime import date

from disputes import reference
from disputes.domain import Category, Claim, Correction, EscalationReason, Evidence, MonthResult
from disputes.rules.categories import CategoryCheck, CategoryFinding, FieldComparison
from disputes.rules.evidence import shift_month, valid_month as _valid_month

RULE_PREFIX = "R-60"
RECORD_BLANK_RULE = f"{RULE_PREFIX}.RECORD_BLANK"
RECORD_BLANK_TEXT = "we furnish a date but our record is blank: escalated for a supervisor, never changed to blank"
TABLE = "account_status_map"
DATE_FIELDS = ("date_opened", "date_closed", "dofd", "date_paid")
FIELDS = ("account_status",) + DATE_FIELDS
FIELD_LABELS = {"account_status": "Status", "date_opened": "Date opened", "date_closed": "Date closed",
                "dofd": "Date of first delinquency", "date_paid": "Date paid"}
SHORT_LABELS = {"account_status": "status", "date_opened": "date opened", "date_closed": "date closed",
                "dofd": "date of first delinquency", "date_paid": "date paid"}
TICK_LETTERS = {"date_opened": "O", "dofd": "D", "date_closed": "C", "date_paid": "P"}
RESULT_WORDS = {"MATCH": "Matches", "MISMATCH": "Differs", "NO_DATA": "No record"}
DOFD_DIFFERS = "Differs, never changed by the system"
DOFD_NOTE = ("The date of first delinquency decides how long an item can be reported. The system escalates "
             "instead of correcting it; a supervisor decides, with counsel.")
PLACEHOLDER_FOOTER = "Status labels are placeholders until the Metro 2 mapping is verified."
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# timeline geometry (integers; the template only copies them into SVG attributes). UX review PR #53 must-fix 1:
# the SVG is drawn at its rendered size (TL_WIDTH user units = CSS px, never scaled by CSS), so the 14px labels
# (app.css .st-tl) stay at body size. TL_WIDTH matches the status section's content width at 1366px; narrower
# screens scroll the figure (overflow-x: auto) instead of shrinking the text.
TL_WIDTH = 920
TL_FONT_PX = 14             # app.css .st-tl font-size; used to decide what text fits
TL_CHAR_PX = 8              # average glyph width at TL_FONT_PX (generous, so labels never overrun a band)
TL_LEFT, TL_RIGHT, TL_SLOT_MIN = 96, 8, 14
TL_PLOT = TL_WIDTH - TL_LEFT - TL_RIGHT
TL_LANE_H, TL_REP_Y, TL_REC_Y = 24, 18, 66
TL_GAP_Y = 60               # baseline of the mark letters, in the gap between the two lanes
TL_AXIS_LINE_Y, TL_AXIS_Y = 96, 114
TL_HEIGHT = 120
TL_MONTH_LABEL_PX = 9 * TL_CHAR_PX      # "Dec 2025" plus a gap
TL_MAX_MONTHS = 60          # a wider disputed span gets no timeline (the table still has every fact)
TL_MIN_MONTHS = 4           # UX review PR #51 item 6: no timeline for a span of 3 cycles or fewer

__all__ = ["check_status", "export_lines", "status_table", "parse_status_claim", "RULE_PREFIX", "FIELDS"]


# ------------------------------------------------------------------ table
def status_table() -> dict:
    t = reference.load(TABLE)
    statuses = {e["code"]: e for e in t["entries"] if e.get("kind") == "STATUS"}
    notes = {e["code"]: e for e in t["entries"] if e.get("kind") == "NOTE"}
    return {"version": t["table_version"], "verified": t["verified"], "statuses": statuses, "notes": notes}


# ------------------------------------------------------------------ helpers
def _day(d: date | None) -> str:
    return f"{d.day} {_MON[d.month - 1]} {d.year}" if d else "—"


def valid_month(m) -> bool:
    """evidence.valid_month plus a year date() can hold ("0000-01" passes the regex but is not a date)."""
    return _valid_month(m) and int(m[:4]) >= 1


def _month_label(m: str) -> str:
    return f"{_MON[int(m[5:7]) - 1]} {m[:4]}" if valid_month(m) else (m or "the reported cycle")


def _date(v) -> date | None:
    if not isinstance(v, str):
        return None
    try:
        return date.fromisoformat(v) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else None
    except ValueError:
        return None


def _opt_date(src: dict | None, key: str) -> tuple[bool, date | None]:
    """(readable, value): key missing or unreadable -> (False, None); null -> (True, None)."""
    if not isinstance(src, dict) or key not in src:
        return False, None
    v = src[key]
    if v is None:
        return True, None
    d = _date(v)
    return (d is not None), d


def _month_end(m: str) -> date:
    y, mo = int(m[:4]), int(m[5:7])
    return date(y, mo, monthrange(y, mo)[1])


def _months_between(a: str, b: str) -> list[str]:
    """Months a..b inclusive. Integer arithmetic: a string loop never ends past year 9999 ("10000-01" < "9999-12")."""
    ia, ib = int(a[:4]) * 12 + int(a[5:7]) - 1, int(b[:4]) * 12 + int(b[5:7]) - 1
    return [shift_month(a, k) for k in range(max(0, ib - ia + 1))]


# ------------------------------------------------------------------ status history
def _history(acct: dict | None, statuses: dict) -> tuple[list[dict] | None, str, list[dict]]:
    """(entries sorted by date | None when unusable, problem, same-date conflicts)."""
    if acct is None:
        return None, "no account record", []
    raw = acct.get("status_history")
    if not isinstance(raw, list) or not raw:
        return None, "no status history in our record", []
    out = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            return None, f"status history entry {i + 1} is unreadable", []
        st, d = e.get("status"), _date(e.get("effective_date"))
        eid = str(e.get("entry_id") or f"#{i + 1}")
        if not isinstance(st, str) or st not in statuses or d is None:
            return None, f"status history entry {eid} has an unknown status or unreadable date", []
        out.append({"entry_id": eid, "status": st, "date": d, "i": i})
    out.sort(key=lambda x: (x["date"], x["i"]))
    conflicts = []
    by_date: dict[date, set] = {}
    for e in out:
        by_date.setdefault(e["date"], set()).add(e["status"])
    for d, sts in sorted(by_date.items()):
        if len(sts) > 1:
            conflicts.append({"date": d, "statuses": sorted(sts),
                              "entry_ids": [e["entry_id"] for e in out if e["date"] == d]})
    if conflicts:
        return None, "two history entries on one date with different statuses", conflicts
    return out, "", []


def _as_of(entries: list[dict], d: date) -> dict | None:
    hit = None
    for e in entries:
        if e["date"] <= d:
            hit = e
    return hit


def _policy_events(entries: list[dict] | None, statuses: dict, start: date | None, end: date | None) -> list[dict]:
    if not entries or start is None:
        return []
    out = []
    prev = None
    for e in entries:
        if prev is not None and prev["status"] == e["status"]:
            prev = e
            continue
        meta = statuses[e["status"]]
        hit = (meta.get("event_on_entry") or (prev is not None and prev["status"] in (meta.get("event_from") or ())))
        if hit and start <= e["date"] <= end:
            frm = statuses[prev["status"]]["label"].lower() if prev else None
            out.append({"kind": "STATUS", "event": e["status"], "date": e["date"], "entry_id": e["entry_id"],
                        "from": prev["status"] if prev else None,
                        "label": (f"Charged off, then {meta['label'].lower()}" if prev and prev["status"] == "CHARGED_OFF"
                                  else meta["label"]) if frm else meta["label"]})
        prev = e
    return out


# ------------------------------------------------------------------ claims (summary only)
_CLAIM_PATTERNS = (
    ("PAID_IN_FULL", re.compile(r"\bpaid\s+(?:(?:it|this|that|my|the)\s+(?:(?:account|loan|card|balance)\s+)?)?(?:in\s+full|off)\b|"
                                r"\bpaid-off\b|\bpay-?off\b", re.I)),
    ("SETTLED", re.compile(r"\bsettle(?:d|ment)\b", re.I)),
    ("CLOSED_BY_CONSUMER", re.compile(r"\b(?:i|we)\s+(?:have\s+)?closed\b|\bclosed\s+(?:it|this|the\s+account|my\s+account)\b|"
                                      r"\b(?:asked|requested)\s+(?:you\s+)?to\s+close\b", re.I)),
    ("TRANSFERRED_OR_SOLD", re.compile(r"\b(?:sold|transferred)\b", re.I)),
    ("CHARGED_OFF", re.compile(r"\bcharged?[\s-]off\b", re.I)),
    ("CURRENT", re.compile(r"\bnever\s+(?:been\s+)?late\b|\b(?:is|was)\s+current\b|\bup\s+to\s+date\b", re.I)),
)


def parse_status_claim(text: str) -> str | None:
    """The status a claim asserts (earliest phrase in the text wins), or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    hits = [(m.start(), code) for code, rx in _CLAIM_PATTERNS for m in [rx.search(text)] if m]
    return min(hits)[1] if hits else None


# ------------------------------------------------------------------ the check
def check_status(*, months: list[str], evidence: list[Evidence], claims: list[Claim]) -> CategoryCheck:
    tbl = status_table()
    statuses = tbl["statuses"]
    by_id = {e.evidence_id: e for e in evidence}
    acct_ev = by_id.get("EV-ACCOUNT")
    acct = acct_ev.content if acct_ev is not None and isinstance(acct_ev.content, dict) else None
    good = sorted({m for m in months or () if valid_month(m)})
    bad = sorted({str(m)[:20] for m in months or () if not valid_month(m)})   # str(): never hash raw input
    esc: list[CategoryFinding] = []
    missing: list[str] = []
    if bad:
        missing.append(f"disputed month(s) not readable: {', '.join(map(str, bad))}")
    if not good:
        missing.append("no readable disputed month")

    history, hist_problem, hist_conflicts = _history(acct, statuses)
    for c in hist_conflicts:
        esc.append(CategoryFinding(EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.HISTORY_CONFLICT", ("EV-ACCOUNT",),
                                   f"status history {', '.join(c['entry_ids'])} on {c['date'].isoformat()}: "
                                   f"{' vs '.join(c['statuses'])}; our records disagree, a supervisor decides"))
    acct_cite = ("EV-ACCOUNT",) if acct is not None else ()

    rows: list[FieldComparison] = []
    corrections: list[Correction] = []
    cycles: list[dict] = []
    blanks: list[tuple[str, str, str, tuple[str, ...]]] = []   # (month, field, furnished date, cites): R-60.RECORD_BLANK
    for m in good or [""]:
        ev = by_id.get(f"EV-CYCLE-{m}") if m else None
        content = ev.content if ev is not None and isinstance(ev.content, dict) else None
        if content is not None and content.get("conflicting_rows"):
            esc.append(CategoryFinding(EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.CYCLE_CONFLICT",
                                       (ev.evidence_id,), f"several system-of-record rows for the {m} cycle"))
            content = None
        cd = _date((content or {}).get("cycle_date"))
        cyc_cite = (ev.evidence_id,) if ev is not None else ()
        cyc = {"month": m, "cycle_date": cd, "fields": {}}
        # ---- status
        rep_raw = (content or {}).get("reported_account_status") if content and "reported_account_status" in content else None
        rep_ok = isinstance(rep_raw, str) and rep_raw in statuses
        entry = _as_of(history, cd) if history is not None and cd is not None else None
        detail = ""
        if not rep_ok:
            detail = (f"reported status {str(rep_raw)[:40]!r} is not in the status table" if content and "reported_account_status" in content
                      else "no reported status for the cycle")
        elif entry is None:
            detail = hist_problem or ("cycle date unreadable" if cd is None else
                                      f"no status in our history on or before {cd.isoformat()}")
        res = (MonthResult.NO_DATA if not rep_ok or entry is None else
               MonthResult.MATCH if rep_raw == entry["status"] else MonthResult.MISMATCH)
        cites = tuple(dict.fromkeys(cyc_cite + acct_cite))
        rec_val = entry["status"] if entry else None
        rows.append(FieldComparison(Category.ACCOUNT_STATUS, "account_status", m, rep_raw if rep_ok else None, rec_val,
                                    res, cites, detail or (f"history {entry['entry_id']} since {entry['date'].isoformat()}"
                                                           if entry else "")))
        cyc["fields"]["account_status"] = {"reported": rep_raw if rep_ok else None, "record": rec_val, "result": res,
                                           "since": entry["date"] if entry else None,
                                           "entry_id": entry["entry_id"] if entry else None, "evidence_ids": list(cites),
                                           "detail": detail}
        if res == MonthResult.NO_DATA:
            missing.append(f"status at {m or 'the reported cycle'} ({detail})")
        elif res == MonthResult.MISMATCH:
            if statuses[rep_raw].get("policy_heavy") or statuses[rec_val].get("policy_heavy"):
                esc.append(CategoryFinding(
                    EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.POLICY_STATUS", cites,
                    f"{m}: reported {statuses[rep_raw]['label']} vs our record {statuses[rec_val]['label']}; "
                    "a policy-heavy status is never changed by the system, a supervisor decides"))
            else:
                corrections.append(Correction(m, "account_status", rep_raw, rec_val))
        # ---- dates
        for f in DATE_FIELDS:
            r_ok, r_val = _opt_date(content, f"reported_{f}")
            s_ok, s_val = _opt_date(acct, f)
            if s_ok and s_val is not None and cd is not None and s_val > cd:
                s_val = None                    # not yet happened at this cycle
            record_blank = False
            if not r_ok or not s_ok or cd is None:
                why = ("no cycle record" if content is None else "cycle date unreadable" if cd is None
                       else "reported value missing or unreadable" if not r_ok else "no value in our account record")
                res = MonthResult.NO_DATA
            elif r_val is not None and s_val is None:
                # UX item 3: we report a date, our record has none as of this cycle. Nothing to compare against:
                # "No record", escalated, never corrected to blank.
                why = f"we report a {SHORT_LABELS[f]}; our record has none as of this cycle"
                res = MonthResult.NO_DATA
                record_blank = True
            else:
                why = ""
                res = MonthResult.MATCH if r_val == s_val else MonthResult.MISMATCH
            cites = tuple(dict.fromkeys(cyc_cite + acct_cite))
            rep_s = r_val.isoformat() if r_val else None
            rec_s = s_val.isoformat() if s_val else None
            rows.append(FieldComparison(Category.ACCOUNT_STATUS, f, m, rep_s, rec_s, res, cites, why))
            cyc["fields"][f] = {"reported": r_val, "record": s_val, "result": res, "evidence_ids": list(cites),
                                "detail": why, "record_blank": record_blank}
            if res == MonthResult.NO_DATA:
                if record_blank:
                    blanks.append((m, f, rep_s, cites))
                else:
                    missing.append(f"{SHORT_LABELS[f]} at {m or 'the reported cycle'} ({why})")
                if record_blank and f == "dofd":
                    esc.append(CategoryFinding(
                        EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.DOFD_MISMATCH", cites,
                        f"{m}: reported date of first delinquency {rep_s} vs no date in our record; "
                        "never changed by the system, a supervisor decides with counsel"))
            elif res == MonthResult.MISMATCH:
                if f == "dofd":
                    esc.append(CategoryFinding(
                        EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.DOFD_MISMATCH", cites,
                        f"{m}: reported date of first delinquency {rep_s or 'blank'} vs our record {rec_s or 'blank'}; "
                        "never changed by the system, a supervisor decides with counsel"))
                else:
                    corrections.append(Correction(m, f, rep_s, rec_s or ""))
        cycles.append(cyc)

    if missing:
        blank_keys = {(b[0], b[1]) for b in blanks}
        cite = tuple(dict.fromkeys(i for r in rows if r.result == MonthResult.NO_DATA
                                   and (r.cycle_month, r.field) not in blank_keys for i in r.evidence_ids))
        esc.append(CategoryFinding(EscalationReason.EVIDENCE_MISSING, f"{RULE_PREFIX}.EVIDENCE_MISSING", cite,
                                   "no record for " + "; ".join(missing)))
    if blanks:
        esc.append(CategoryFinding(
            EscalationReason.EVIDENCE_MISSING, RECORD_BLANK_RULE, tuple(dict.fromkeys(i for b in blanks for i in b[3])),
            RECORD_BLANK_TEXT + ". " + "; ".join(
                f"{_month_label(m)} cycle: we report {SHORT_LABELS[f]} {_day(_date(r))}, our record has none"
                for m, f, r, _ in blanks) + "."))

    # ---- policy events (status history in the period; bankruptcy or settlement notes at any date)
    start = date(int(good[0][:4]), int(good[0][5:7]), 1) if good else None
    end = _month_end(good[-1]) if good else None
    events = _policy_events(history, statuses, start, end)
    for e in events:
        e["evidence_ids"] = ["EV-ACCOUNT"]
        e["source"] = f"status history {e['entry_id']}"
    for eid in sorted((i for i in by_id if i.startswith("EV-NOTE-")), key=lambda s: (len(s), s)):
        n = by_id[eid].content if isinstance(by_id[eid].content, dict) else {}
        t = n.get("type")
        if isinstance(t, str) and t in tbl["notes"]:
            events.append({"kind": "NOTE", "event": t, "date": _date(n.get("start_date")), "entry_id": n.get("note_id"),
                           "from": None, "label": tbl["notes"][t]["label"], "evidence_ids": [eid],
                           "source": f"note {n.get('note_id') or eid}"})
    for e in events:
        where = "inside the disputed period" if e["kind"] == "STATUS" else "on file"
        e["text"] = (f"{e['label']} on {_day(e['date'])}, {where}: a supervisor decides." if e["date"]
                     else f"{e['label']} {where}: a supervisor decides.")
        esc.append(CategoryFinding(EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.POLICY_EVENT",
                                   tuple(e["evidence_ids"]),
                                   f"{e['event']} {e['date'].isoformat() if e['date'] else '(no date)'} ({e['source']})"))

    # ---- claims (summary only; decide() owns claim rules)
    latest = cycles[-1]["fields"]["account_status"] if cycles else {}
    claim_view = []
    for c in claims or ():
        asserted = parse_status_claim(c.quote or c.text) or (parse_status_claim(c.text) if c.text != c.quote else None)
        if asserted is None and c.claim_type != "ACCOUNT_STATUS":
            continue
        has = bool(history) and asserted is not None and any(h["status"] == asserted for h in history)
        claim_view.append({
            "claim_id": c.claim_id, "quote": c.quote or c.text, "source_id": c.source_id, "asserted": asserted,
            "asserted_label": statuses[asserted]["label"] if asserted else "—",
            "record_has_status": has if asserted else None,
            "our_record": (f"Our record: {statuses[latest['record']]['label']} since {_day(latest['since'])}"
                           if latest.get("record") else "Our record: no status on file"),
            "summary": (("Our status history includes " if has else "Our status history does not include ")
                        + statuses[asserted]["label"].lower() + ".") if asserted else "No status named."})

    view = _view(cycles=cycles, statuses=statuses, tbl=tbl, events=events, escalations=esc, corrections=corrections,
                 claims=claim_view, by_id=by_id, good=good)
    return CategoryCheck(Category.ACCOUNT_STATUS, tuple(rows), tuple(esc), tuple(corrections), view)


# ------------------------------------------------------------------ view (UX-60.1..60.6)
def _show(field: str, v, statuses: dict) -> str:
    if v is None:
        return "—"
    if field == "account_status":
        return statuses[v]["label"] if v in statuses else str(v)
    return _day(v) if isinstance(v, date) else str(v)


def _row(m: str, field: str, f: dict, statuses: dict) -> dict:
    res = f["result"].value
    is_dofd = field == "dofd"
    rec = _show(field, f["record"], statuses)
    since = f"since {_day(f['since'])}" if field == "account_status" and f.get("since") else ""
    return {"cycle_month": m, "cycle_label": _month_label(m), "field": field, "label": FIELD_LABELS[field],
            "reported": _show(field, f["reported"], statuses), "record": rec, "record_since": since,
            "result": res, "result_words": DOFD_DIFFERS if is_dofd and res == "MISMATCH" else RESULT_WORDS[res],
            "evidence_ids": list(f["evidence_ids"]), "detail": f.get("detail", ""), "is_dofd": is_dofd,
            "record_blank": bool(f.get("record_blank")),
            "dofd_escalated": is_dofd and (res == "MISMATCH" or bool(f.get("record_blank"))),
            "anchor": f"st-{m or 'cycle'}-{field}", "timeline_anchor": f"st-tl-{m or 'cycle'}"}


def _view(*, cycles, statuses, tbl, events, escalations, corrections, claims, by_id, good) -> dict:
    head = cycles[-1]
    hm = head["month"]
    rows = [_row(hm, f, head["fields"][f], statuses) for f in FIELDS]
    other_rows = [_row(c["month"], f, c["fields"][f], statuses) for c in cycles[:-1] for f in FIELDS
                  if c["fields"][f]["result"] != MonthResult.MATCH]
    matched_cycles = [c for c in cycles[:-1] if all(c["fields"][f]["result"] == MonthResult.MATCH for f in FIELDS)]
    all_rows = rows + other_rows
    differs = [r for r in all_rows if r["result"] == "MISMATCH"]
    nodata = [r for r in all_rows if r["result"] == "NO_DATA"]
    result = "MISMATCH" if differs else "NO_DATA" if nodata else "MATCH"
    rule_ids = sorted({e.rule_id for e in escalations})
    dofd_cycles = [r["cycle_label"] for r in all_rows if r["dofd_escalated"]]
    status_events = [e for e in events]
    acdv = by_id.get("EV-ACDV")
    cra = (acdv.content or {}).get("cra") if acdv is not None and isinstance(acdv.content, dict) else None

    def names(rs):
        """UX item 2: one entry per field, never the cycle in the field name: "date of first delinquency (2 cycles)"."""
        by_field: dict[str, list[str]] = {}
        for r in rs:
            by_field.setdefault(r["field"], [])
            if r["cycle_month"] not in by_field[r["field"]]:
                by_field[r["field"]].append(r["cycle_month"])
        return [SHORT_LABELS[f] + (f" ({len(ms)} cycles)" if len(ms) > 1 else "")
                for f in FIELDS if f in by_field for ms in [by_field[f]]]

    also = [r for r in other_rows]
    also_line = ""
    if also:
        dif = [f"{r['cycle_label']} {SHORT_LABELS[r['field']]}" for r in also if r["result"] == "MISMATCH"]
        nod = [f"{r['cycle_label']} {SHORT_LABELS[r['field']]}" for r in also if r["result"] == "NO_DATA"]
        bits = []
        if dif:
            bits.append("Also differs: " + ", ".join(dif) + ".")
        if nod:
            bits.append("Also no record: " + ", ".join(nod) + ".")
        also_line = " ".join(bits)
    matched_line = ""
    if matched_cycles:
        matched_line = "Other cycles compared, every field matching: " + ", ".join(
            f"{_month_label(c['month'])} ({_show('account_status', c['fields']['account_status']['reported'], statuses)})"
            for c in matched_cycles) + "."

    headline = _headline(hm=hm, rows=rows, other_rows=other_rows, events=status_events, dofd=bool(dofd_cycles),
                         n_cycles=len(cycles),
                         corrections=corrections,
                         missing=f"{RULE_PREFIX}.EVIDENCE_MISSING" in rule_ids, blank=RECORD_BLANK_RULE in rule_ids,
                         policy_status=f"{RULE_PREFIX}.POLICY_STATUS" in rule_ids,
                         conflict=bool({f"{RULE_PREFIX}.CYCLE_CONFLICT", f"{RULE_PREFIX}.HISTORY_CONFLICT"} & set(rule_ids)))
    n_cycles = len(cycles)
    summary = ("5 fields compared: status, 4 dates" if n_cycles == 1
               else f"5 fields compared in {n_cycles} cycles: status, 4 dates")
    policy_notes = [{"rule_id": f"{RULE_PREFIX}.POLICY_EVENT", "kind": e["kind"], "event": e["event"],
                     "label": e["label"], "date": e["date"].isoformat() if e["date"] else None, "day": _day(e["date"]),
                     "text": e["text"], "source": e["source"], "evidence_ids": e["evidence_ids"]} for e in events]
    corrected = []
    for c in corrections:
        n = f"{FIELD_LABELS[c.field].lower()} ({_month_label(c.month)})"
        if n not in corrected:
            corrected.append(n)
    return {
        "category": "ACCOUNT_STATUS", "rules_prefix": RULE_PREFIX, "table_version": tbl["version"],
        "table_verified": tbl["verified"],
        "headline_month": hm, "headline_month_label": _month_label(hm),
        "headline_cycle_day": _day(head["cycle_date"]), "cra": cra,
        "column_reported": f"We report ({cra + ', ' if cra else ''}{_month_label(hm)} cycle)",
        "headline": headline, "result": result, "result_words": RESULT_WORDS[result], "summary": summary,
        "differs_fields": names(differs), "no_record_fields": names(nodata),
        "rows": rows, "other_rows": other_rows, "also_line": also_line, "matched_cycles_line": matched_line,
        "cycles_compared": [c["month"] for c in cycles],
        "dofd_differs": bool(dofd_cycles), "dofd_cycles": dofd_cycles, "dofd_note": DOFD_NOTE if dofd_cycles else "",
        "record_blank_note": next((e.detail[:1].upper() + e.detail[1:] for e in escalations
                                   if e.rule_id == RECORD_BLANK_RULE), ""),
        "record_blank_rows": [r["anchor"] for r in rows + other_rows if r.get("record_blank")],
        "policy_notes": policy_notes, "claims": claims,
        "correction_proposed": bool(corrections), "corrected_fields": corrected,
        "rule_ids": rule_ids, "placeholder_footer": PLACEHOLDER_FOOTER,
        "timeline": _timeline(cycles, statuses, good, rows),
    }


def _months_words(ms: list[str]) -> str:
    """["2026-04", "2026-05"] -> "Apr, May 2026"; the year is written once per run of months in one year."""
    groups: list[tuple[str, list[str]]] = []
    for m in sorted(ms):
        if not valid_month(m):
            continue
        if groups and groups[-1][0] == m[:4]:
            groups[-1][1].append(_MON[int(m[5:7]) - 1])
        else:
            groups.append((m[:4], [_MON[int(m[5:7]) - 1]]))
    return ", ".join(f"{', '.join(mm)} {y}" for y, mm in groups)


def _field_sentence(field: str, months: list[str], verb: str, hm: str, n_cycles: int) -> str:
    """"Date of first delinquency differs in 2 cycles (Apr, May 2026)." (UX item 1: no field name, no repetition)."""
    label = FIELD_LABELS[field]
    if n_cycles == 1 or months == [hm]:
        return f"{label} {verb}."
    if len(months) == 1:
        return f"{label} {verb} in {_months_words(months)}."
    return f"{label} {verb} in {len(months)} cycles ({_months_words(months)})."


def _headline(*, hm, rows, other_rows, events, dofd, corrections, missing, policy_status, conflict, n_cycles=1,
              blank=False) -> str:
    """UX-60.1 / UX-MC, rewritten per UX review PR #51 item 1: one sentence per field across every compared
    cycle ("Date of first delinquency differs in 2 cycles (Apr, May 2026)."), no rule or field codes.
    Correction wording only when a correction is proposed."""
    st = rows[0]
    cyc = f"{_month_label(hm)} cycle" if hm else "Reported cycle"
    if st["result"] == "MATCH":
        # UX review PR #53 follow-up 4: the RECORD_BLANK headline says each thing once
        parts = [f"{cyc}: status {st['reported']} matches" + ("." if blank else " our record.")]
    elif st["result"] == "MISMATCH":
        parts = [f"{cyc}: we report {st['reported']}; our record shows {st['record']}"
                 + (f" ({st['record_since']})." if st["record_since"] else ".")]
    else:
        parts = [f"{cyc}: no status to compare."]
    all_rows = rows + other_rows
    for res, verb in (("MISMATCH", "differs"), ("NO_DATA", "has no record to compare")):
        for f in FIELDS:
            ms = [r["cycle_month"] for r in all_rows if r["field"] == f and r["result"] == res
                  and not (f == "account_status" and r["cycle_month"] == hm) and not r.get("record_blank")]
            if ms:
                parts.append(_field_sentence(f, list(dict.fromkeys(ms)), verb, hm, n_cycles))
    if not any(r["field"] != "account_status" and r["result"] != "MATCH" for r in all_rows):
        parts.append("All 4 dates match.")
    for e in events:
        parts.append(e["text"])
    if policy_status:
        parts.append("A settled, charged-off or transferred status differs; the system never changes it.")
    if conflict:
        parts.append("Our records disagree.")
    if missing:
        parts.append("Escalated: a record we need is missing.")
    if blank:       # R-60.RECORD_BLANK (PM ruling 2026-12-08): escalate, never blank. UX review PR #53 item 4.
        for r in (x for x in all_rows if x.get("record_blank")):
            where = "" if r["cycle_month"] == hm else f" ({_month_label(r['cycle_month'])} cycle)"
            parts.append(f"{r['label']}: we report {r['reported']}; our record has none{where}.")
    never_blank = "; the system never changes it to blank." if blank else "."
    if dofd:
        parts.append("A supervisor decides, with counsel" + never_blank)
    elif blank:
        parts.append("A supervisor decides" + never_blank)
    if not dofd and not blank and (policy_status or conflict) and not events:   # event texts already end "a supervisor decides"
        parts.append("A supervisor decides.")
    if corrections and not (dofd or events or policy_status or conflict or missing or blank):
        flds = []
        for c in corrections:
            n = SHORT_LABELS[c.field]
            if n not in flds:
                flds.append(n)
        parts.append("Fields to correct: " + ", ".join(flds) + ".")
    return " ".join(parts)


def _timeline(cycles, statuses, good, head_rows) -> dict:
    """Two lanes (we report / our record) on one month axis over the disputed span; integer geometry only."""
    if not good:
        return {"months": [], "width": 0, "height": 0}
    ia = int(good[0][:4]) * 12 + int(good[0][5:7])
    ib = int(good[-1][:4]) * 12 + int(good[-1][5:7])
    if ib - ia + 1 > TL_MAX_MONTHS:
        return {"months": [], "width": 0, "height": 0, "too_long": True}
    span = _months_between(good[0], good[-1])
    n = len(span)
    if n < TL_MIN_MONTHS:
        return {"months": [], "width": 0, "height": 0, "short": True}
    slot = max(TL_SLOT_MIN, TL_PLOT // n)
    width = TL_LEFT + n * slot + TL_RIGHT
    idx = {m: i for i, m in enumerate(span)}
    x_of = {m: TL_LEFT + i * slot for i, m in enumerate(span)}
    by_month = {c["month"]: c for c in cycles}
    disputed = set(good)

    def band_cls(code):
        return f"tl-band tl-{statuses[code].get('band', 'neutral')}" if code in statuses else "tl-band tl-none"

    lanes = []
    for lane, key, y in (("We report", "reported", TL_REP_Y), ("Our record", "record", TL_REC_Y)):
        bands = []
        for m in span:
            if m not in disputed:
                continue
            v = by_month[m]["fields"]["account_status"][key]
            if bands and bands[-1]["code"] == v and bands[-1]["end_idx"] == idx[m] - 1:
                bands[-1]["width"] += slot
                bands[-1]["end_idx"] = idx[m]
            else:
                bands.append({"code": v, "x": x_of[m], "width": slot, "end_idx": idx[m]})
        for b in bands:
            label = statuses[b["code"]]["label"] if b["code"] in statuses else "No record"
            inside = b["width"] >= TL_CHAR_PX * len(label) + 12
            b.update(y=y, height=TL_LANE_H, cls=band_cls(b["code"]), label=label, inside=inside,
                     label_x=b["x"] + 6, label_y=y + TL_LANE_H - 7)
            b.pop("end_idx")
        lanes.append({"label": lane, "y": y, "label_y": y + TL_LANE_H - 7, "bands": bands})

    first, last = date(int(span[0][:4]), int(span[0][5:7]), 1), _month_end(span[-1])
    head = cycles[-1]
    differs = {r["field"] for r in head_rows if r["result"] == "MISMATCH"}

    def x_for(d: date) -> int:
        return x_of[f"{d.year:04d}-{d.month:02d}"] + (d.day - 1) * slot // 31

    # UX review PR #53 must-fix 1: one mark per date. When both lanes carry the same field on the same date, a
    # single mark spans both lanes; otherwise each lane gets its own mark. Letters sit in the gap between the
    # lanes and never overlap: a letter within one glyph of the previous one moves right.
    ticks = []
    rep_y1, rep_y2 = TL_REP_Y - 4, TL_REP_Y + TL_LANE_H + 2
    rec_y1, rec_y2 = TL_REC_Y - 2, TL_REC_Y + TL_LANE_H + 4
    for f in ("date_opened", "dofd", "date_closed", "date_paid"):
        rd, sd = head["fields"][f]["reported"], head["fields"][f]["record"]
        rd = rd if isinstance(rd, date) and first <= rd <= last else None
        sd = sd if isinstance(sd, date) and first <= sd <= last else None
        cls = "tl-tick" + (" tl-tick-differs" if f in differs else "")
        if rd is not None and rd == sd:
            ticks.append({"field": f, "x": x_for(rd), "y1": rep_y1, "y2": rec_y2, "lanes": "both", "cls": cls})
            continue
        for d, y1, y2, lane in ((rd, rep_y1, rep_y2, "reported"), (sd, rec_y1, rec_y2, "record")):
            if d is not None:
                ticks.append({"field": f, "x": x_for(d), "y1": y1, "y2": y2, "lanes": lane, "cls": cls})
    ticks.sort(key=lambda k: (k["x"], k["field"]))
    last_x = None
    for k in ticks:
        lx = k["x"] + 3
        if last_x is not None and lx < last_x + TL_CHAR_PX + 4:
            lx = last_x + TL_CHAR_PX + 4
        k.update(letter=TICK_LETTERS[k["field"]], letter_x=lx, letter_y=TL_GAP_Y)
        last_x = lx
    shade = [{"x": x_of[m], "y": TL_REP_Y - 8, "width": slot, "height": TL_AXIS_LINE_Y - (TL_REP_Y - 8),
              "month": m} for m in span if m in disputed]
    every = max(1, -(-TL_MONTH_LABEL_PX // slot))     # ceil: never two month labels closer than one label width
    axis = [{"x": x_of[m] + 4, "y": TL_AXIS_Y, "text": _month_label(m), "anchor": f"st-tl-{m}", "month": m,
             "x0": x_of[m], "w": slot, "show": i % every == 0} for i, m in enumerate(span)]
    return {"months": span, "width": width, "height": TL_HEIGHT, "slot": slot, "left": TL_LEFT, "lanes": lanes,
            "ticks": ticks, "shade": shade, "axis": axis, "axis_y1": TL_AXIS_LINE_Y}


def export_lines(view: dict) -> list[str]:
    """Plain-text "Status and dates" section (UX-60.5) for exports that are not HTML: same rows, same order,
    evidence IDs per row. The HTML export uses templates/_status_export.html."""
    if not view:
        return []
    out = ["Status and dates", view["headline"], f"Field | {view['column_reported']} | Our record | Result | Evidence IDs"]
    for r in view["rows"]:
        rec = r["record"] + (f" ({r['record_since']})" if r["record_since"] else "")
        out.append(f"{r['label']} | {r['reported']} | {rec} | {r['result_words']} | {', '.join(r['evidence_ids'])}")
        if r["field"] == "account_status":
            for p in view["policy_notes"]:
                out.append(f"  Note: {p['text']} | {p['source']} | {', '.join(p['evidence_ids'])}")
    if view["other_rows"]:      # UX item 4: grouped under their cycle, never in the field name
        out.append("Earlier cycles (only fields that differ or have no record)")
    last = None
    for r in view["other_rows"]:
        if r["cycle_month"] != last:
            out.append(f"{r['cycle_label']} cycle")
            last = r["cycle_month"]
        rec = r["record"] + (f" ({r['record_since']})" if r["record_since"] else "")
        out.append(f"{r['label']} | {r['reported']} | {rec} | {r['result_words']} | {', '.join(r['evidence_ids'])}")
    if view["matched_cycles_line"]:
        out.append(view["matched_cycles_line"])
    if view.get("record_blank_note"):
        out.append(view["record_blank_note"])
    if view["dofd_note"]:
        out.append(view["dofd_note"])
    for c in view["claims"]:
        out.append(f"Consumer's claim {c['claim_id']} ({c['source_id']}): \"{c['quote']}\" | {c['summary']}")
    out.append(view["placeholder_footer"])
    return out
