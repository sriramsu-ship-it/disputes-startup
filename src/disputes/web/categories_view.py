"""Batch 2 multi-category presentation (docs/ux/batch2-design-notes.md §0, UX-MC.1-4). OWNER: web. No writes.

Reads the stored artifacts only (COMPARISON, CATEGORY_CHECKS, DECISION, CLASSIFICATION via the case's
categories), so a case renders the same months later as on the day it was decided:
- `strip(b)`: the "What was compared" strip, one row per investigated category, problem categories first,
  then the fixed order payment history, account status, balance; each row has a generated summary, a result
  chip in words and whether its `<details>` section opens by default;
- `verdict(b)`: one sentence naming the deciding category and rule (UX-MC.4);
- `correction_groups(corrections)`: corrected fields grouped by category, in plain words.
All text is plain strings (autoescaped by Jinja); nothing here is HTML.
"""
from __future__ import annotations

from disputes.domain import ArtifactKind

ORDER = ("PAYMENT_HISTORY", "ACCOUNT_STATUS", "BALANCE")
NAMES = {"PAYMENT_HISTORY": "Payment history", "ACCOUNT_STATUS": "Account status", "BALANCE": "Balance"}
KEYS = {"PAYMENT_HISTORY": "ph", "ACCOUNT_STATUS": "status", "BALANCE": "balance"}
CHIP = {"MATCH": "res-MATCH", "MISMATCH": "res-MISMATCH", "NO_DATA": "res-NO_DATA", "ESCALATED": "res-NO_DATA"}
# UX review PR #51: a category whose fields all match but which escalated is never a neutral "Matches".
ESCALATED_WORDS = "Matches · escalated"
# Strip sort order (UX review PR #51): Differs, Matches · escalated, No record, Matches; then the fixed order.
RESULT_ORDER = {"MISMATCH": 0, "ESCALATED": 1, "NO_DATA": 2, "MATCH": 3}
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Plain words for the batch 2 rule IDs (verdict line). Unknown IDs fall back to the escalation reason's label.
RULE_WORDS = {
    "R-60.DOFD_MISMATCH": "the date of first delinquency differs, which the system never changes",
    "R-60.POLICY_EVENT": "a settlement, charge-off then payment, transfer or sale, or a bankruptcy or settlement "
                         "note falls in the disputed period; a supervisor decides",
    "R-60.POLICY_STATUS": "the status differs and one side is settled, charged off, transferred or sold; "
                          "a supervisor decides",
    "R-60.EVIDENCE_MISSING": "a status or date record we need is missing",
    "R-60.RECORD_BLANK": "we furnish a date but our record is blank; the system never blanks it",
    "G-b2": "the consumer refers to a document we did not receive",
    "G-b2.NO_CLAIMS": "we could not identify what the consumer contests, so a person reads it",
    "R-60.HISTORY_CONFLICT": "two status history entries on one date disagree",
    "R-60.CYCLE_CONFLICT": "several system-of-record rows exist for one disputed cycle",
    "R-61.LEDGER_UNRECONCILED": "the ledger and our cycle balance disagree; the system never picks one",
    "R-61.NO_AGREED_BALANCE": "there is no cycle before the disputed period, so no agreed starting balance",
    "R-61.LEDGER_INCOMPLETE": "a month of ledger postings in the window is missing",
    "R-61.LEDGER_MALFORMED": "a ledger posting cannot be read",
    "R-61.EVIDENCE_MISSING": "a balance record we need is missing",
    "R-61.CYCLE_CONFLICT": "several system-of-record rows exist for one cycle",
    "R-61.CLAIM_NO_POSTING": "the consumer claims a payment we have no posting for",
    "R-10.DOFD_NEVER_MODIFIED": "a change to the date of first delinquency was refused",
    "R-10.EVIDENCE_MISSING": "a month's record we need is missing",
    "R-10.EVIDENCE_CONFLICT.CYCLE_ROWS": "several system-of-record rows exist for a disputed month",
    "R-10.EVIDENCE_CONFLICT.NOTE": "a hardship, deferral or forbearance note covers a disputed month",
    "R-08.MONTHS_UNDETERMINED": "the disputed months are unclear",
}


# R-54.NOTHING_FOUND (rules 2.1.0, PM ruling 2026-12-11): one rule ID per evidence-critical step, in plain words.
def _nothing_found_words() -> dict[str, str]:
    from disputes.investigation.log import PLAIN_LABELS
    from disputes.rules.outcome import NOT_APPLICABLE_RULE_ID, NOTHING_FOUND_RULE_ID
    out = {f"{NOTHING_FOUND_RULE_ID}.{t}": f"nothing was found for a required check: {w.lower()}"
           for t, w in PLAIN_LABELS.items()}
    out.update({f"{NOT_APPLICABLE_RULE_ID}.{t}": f"a required check was marked not applicable: {w.lower()}"
                for t, w in PLAIN_LABELS.items()})
    return out


RULE_WORDS.update(_nothing_found_words())

_BAL_UNAVAILABLE = ("R-61.EVIDENCE_MISSING", "R-61.NO_AGREED_BALANCE", "R-61.LEDGER_INCOMPLETE",
                    "R-61.LEDGER_MALFORMED")


def month_words(ym) -> str:
    try:
        return f"{_MON[int(ym[5:7]) - 1]} {ym[:4]}"
    except (TypeError, ValueError, IndexError):
        return str(ym or "")


def _join(words: list[str]) -> str:
    words = [w for w in words if w]
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


def category_words(cats) -> str:
    """UX review PR #51 item 11: "Balance, payment history and account status" from the UXF-5 label table
    (views.CATEGORY_WORDS), in the order given; unknown codes are lower-cased words, never raw enums."""
    from disputes.web.views import CATEGORY_WORDS
    words = [CATEGORY_WORDS.get(str(c), str(c).replace("_", " ").lower()) for c in cats or ()]
    out = _join(words)
    return out[:1].upper() + out[1:] if out else ""


def _escalated_summary(rules: list[str], notes: list[dict] | None = None) -> str:
    """"All fields match. Settled on 2 Sep 2026, inside the disputed period: a supervisor decides." Names the
    policy event when there is one, else the first escalating rule in plain words."""
    if notes:
        return "All fields match. " + str(notes[0].get("text") or "")
    why = next((RULE_WORDS[r] for r in rules if r in RULE_WORDS), "a rule escalated the case")
    return f"All fields match. Escalated because {why}: a supervisor decides."


def checks_by_category(b) -> dict[str, dict]:
    data = b.get(ArtifactKind.CATEGORY_CHECKS) or {}
    out = {}
    for k in (data.get("checks") or []) if isinstance(data, dict) else []:
        if isinstance(k, dict) and k.get("category"):
            out[str(k["category"])] = k
    return out


def investigated(b) -> list[str]:
    """Investigated categories in fixed order, or [] when the case never reached investigation."""
    cats = [str(c) for c in (b.case.get("categories") or [])]
    inv = [c for c in ORDER if c in cats]
    if not inv or set(cats) - set(ORDER):
        return []
    reached = b.get(ArtifactKind.COMPARISON) is not None or bool(checks_by_category(b))
    return inv if reached else []


def _escalated_rules(check: dict) -> list[str]:
    return [str(f.get("rule_id")) for f in check.get("escalations") or [] if f.get("rule_id")]


def _ph_row(comparison: list[dict]) -> dict:
    n = len(comparison)
    differs = [month_words(c.get("month")) for c in comparison if c.get("result") == "MISMATCH"]
    nodata = [month_words(c.get("month")) for c in comparison if c.get("result") == "NO_DATA"]
    summary = f"{n} month{'s' if n != 1 else ''} compared" if n else "No month could be compared"
    if differs:
        result, words = "MISMATCH", f"{len(differs)} differs: {', '.join(differs)}"
    elif nodata or not n:
        result, words = "NO_DATA", ("No record: " + ", ".join(nodata)) if nodata else "No record"
    else:
        result, words = "MATCH", "Matches"
    return {"summary": summary, "result": result, "words": words, "escalated": [], "problem": result != "MATCH"}


def _status_row(check: dict) -> dict:
    v = check.get("view") or {}
    rules = _escalated_rules(check)
    differs, nodata = list(v.get("differs_fields") or []), list(v.get("no_record_fields") or [])
    summary = v.get("summary") or "Status and dates compared"
    if differs:      # UX item 2: "Differs: date of first delinquency (2 cycles)"
        result, words = "MISMATCH", "Differs: " + ", ".join(differs)
    elif nodata:
        result, words = "NO_DATA", "No record: " + ", ".join(nodata)
    elif rules:
        result, words = "ESCALATED", ESCALATED_WORDS
        summary = _escalated_summary(rules, v.get("policy_notes"))
    else:
        result, words = "MATCH", "Matches"
    return {"summary": summary, "result": result, "words": words,
            "escalated": rules, "problem": result != "MATCH"}


def _balance_row(check: dict) -> dict:
    from disputes.rules.balance import money
    v = check.get("view") or {}
    rules = _escalated_rules(check)
    rec = v.get("ledger_status") or "not checked"
    summary = f"Reported {v.get('reported', '—')} vs our record {v.get('record', '—')}; ledger {rec}"
    if v.get("no_agreed_balance"):
        summary = f"Reported {v.get('reported', '—')} vs our record {v.get('record', '—')}; no agreed starting balance"
    parts, result = [], "MATCH"
    if v.get("balance_result") == "MISMATCH":
        d = v.get("diff_cents")
        parts.append(f"Differs by {money(abs(d))}" if isinstance(d, int) else "Balance differs")
        result = "MISMATCH"
    if (v.get("past_due") or {}).get("result") == "MISMATCH":
        parts.append("amount past due differs")
        result = "MISMATCH"
    if v.get("reconciled") is False:
        parts.append("ledger disagrees with our record")
        result = "MISMATCH"
    rows_nodata = any(r.get("result") == "NO_DATA" for r in check.get("rows") or [])
    if result == "MATCH" and (rows_nodata or set(rules) & set(_BAL_UNAVAILABLE)):
        result, parts = "NO_DATA", ["No record"]
    elif result == "MATCH" and rules:
        result, parts = "ESCALATED", [ESCALATED_WORDS]
        summary = _escalated_summary(rules)
    words = "; ".join(parts) if parts else "Matches"
    return {"summary": summary, "result": result, "words": words[:1].upper() + words[1:], "escalated": rules,
            "problem": result != "MATCH"}


def strip(b) -> dict | None:
    """UX-MC.1/2: rows for the strip and the per-category `<details>` sections; None before investigation."""
    cats = investigated(b)
    if not cats:
        return None
    checks = checks_by_category(b)
    rows = []
    for c in cats:
        if c == "PAYMENT_HISTORY":
            r = _ph_row(list(b.get(ArtifactKind.COMPARISON) or []))
        elif c in checks:
            r = _status_row(checks[c]) if c == "ACCOUNT_STATUS" else _balance_row(checks[c])
        else:   # the category was not checked (e.g. a system error): never shown as a match
            r = {"summary": "Not compared", "result": "NO_DATA", "words": "No record", "escalated": [], "problem": True}
        rows.append({"category": c, "name": NAMES[c], "key": KEYS[c], "anchor": f"cat-{KEYS[c]}",
                     "chip": CHIP[r["result"]], "open": r["problem"], **r})
    rows.sort(key=lambda r: (RESULT_ORDER.get(r["result"], 2), ORDER.index(r["category"])))
    return {"rows": rows, "categories_words": category_words([r["category"] for r in rows]), "status": (checks.get("ACCOUNT_STATUS") or {}).get("view") if "ACCOUNT_STATUS" in cats else None,
            "balance": (checks.get("BALANCE") or {}).get("view") if "BALANCE" in cats else None,
            "ph": "PAYMENT_HISTORY" in cats, "multi": len(cats) > 1}


# ---------------------------------------------------------------- verdict (UX-MC.4)
def _rule_category(rule_id: str, cats: list[str]) -> str | None:
    if rule_id.startswith("R-60.") or rule_id.startswith("R-10.ACCOUNT_STATUS") or rule_id == "R-10.DOFD_NEVER_MODIFIED":
        return "ACCOUNT_STATUS"
    if rule_id.startswith("R-61.") or rule_id.startswith("R-10.BALANCE"):
        return "BALANCE"
    if rule_id.startswith("R-10.CATEGORY_NOT_CHECKED"):
        return None
    if "PAYMENT_HISTORY" in cats and (rule_id.startswith(("R-09", "R-08", "R-10.EVIDENCE_MISSING",
                                                           "R-10.EVIDENCE_CONFLICT.CYCLE_ROWS",
                                                           "R-10.EVIDENCE_CONFLICT.NOTE"))):
        return "PAYMENT_HISTORY"
    return None


def verdict(b, st: dict | None = None) -> dict | None:
    """{text, rule_ids, category}: names the deciding category and rule; None without a decision."""
    from disputes.web.views import REASON_LABELS
    d = b.get(ArtifactKind.DECISION) or {}
    outcome = d.get("outcome")
    if not outcome:
        return None
    st = st if st is not None else strip(b)
    cats = [r["category"] for r in (st or {}).get("rows", [])]
    if not cats:
        return None
    by_cat = {r["category"]: r for r in st["rows"]}
    firings = [f for f in d.get("firings") or [] if f.get("result") in set(d.get("escalation_reasons") or [])]
    if outcome == "ESCALATED":
        deciding: dict[str, list[dict]] = {}
        general = []
        for f in firings:
            cat = _rule_category(str(f.get("rule_id")), cats)
            (deciding.setdefault(cat, []) if cat else general).append(f)
        bits, rules = [], []
        for cat in ORDER:
            fs = deciding.get(cat)
            if not fs:
                continue
            f = fs[0]
            rules.append(f["rule_id"])
            why = RULE_WORDS.get(f["rule_id"]) or REASON_LABELS.get(f.get("result"), f.get("result", "")).lower()
            bits.append(f"{NAMES[cat].lower()}: {why}")
        if not bits and general:
            f = general[0]
            rules.append(f["rule_id"])
            bits.append(RULE_WORDS.get(f["rule_id"]) or REASON_LABELS.get(f.get("result"), f.get("result", "")).lower())
        if not bits:
            bits = [", ".join(REASON_LABELS.get(r, r).lower() for r in d.get("escalation_reasons") or [])]
        text = "Escalated because " + "; and ".join(bits) + "."
        lead_cat = next((c for c in ORDER if c in deciding), None)
        ok = [NAMES[c] for c in cats if c not in deciding and by_cat[c]["result"] == "MATCH"]
    elif outcome == "MODIFY":
        changed = [c for c in ORDER if any(g["category"] == c for g in correction_groups(d.get("corrections") or []))]
        rules = [f["rule_id"] for f in d.get("firings") or [] if f.get("result") == "MODIFY"]
        text = "Modify because " + _join([f"{NAMES[c].lower()} differs" for c in changed]) + \
               " and our record is complete, so the system proposes our values."
        lead_cat = changed[0] if changed else None
        ok = [NAMES[c] for c in cats if c not in changed and by_cat[c]["result"] == "MATCH"]
    elif outcome == "VERIFIED_AS_REPORTED":
        rules = [f["rule_id"] for f in d.get("firings") or [] if f.get("result") == outcome]
        text = "Verified as reported: every compared field matches in " + _join([NAMES[c].lower() for c in cats]) + \
               ", and every claim is contradicted by our records."
        lead_cat, ok = None, []
    else:
        return None
    if ok:      # UX item 12: category names lower case mid-sentence ("Payment history and account status match.")
        ok_words = _join([ok[0]] + [w.lower() for w in ok[1:]])
        text += f" {ok_words} {'match' if len(ok) > 1 else 'matches'}."
    return {"text": text, "rule_ids": rules, "category": lead_cat, "category_name": NAMES.get(lead_cat or "", None)}


# ---------------------------------------------------------------- corrections grouped by category
def correction_line(c: dict) -> str:
    from disputes.corrections import FIELD_LABELS, value_words
    from disputes.web.views import rating_words
    f = c.get("field") or "payment_rating"
    rep, cor = c.get("reported", c.get("from")), c.get("corrected", c.get("to"))
    if f == "payment_rating":
        return f"{month_words(c.get('month'))}: {rating_words(rep)} → {rating_words(cor)}"
    return (f"{month_words(c.get('month'))} {FIELD_LABELS.get(f, f)}: "
            f"{value_words(f, rep)} → {value_words(f, cor)}")


def correction_groups(corrections: list[dict]) -> list[dict]:
    """[{category, name, lines}] in the fixed category order; fields outside the map go last as 'Other'."""
    from disputes.corrections import FIELD_CATEGORY
    groups: dict[str, list[str]] = {}
    for c in corrections or []:
        cat = FIELD_CATEGORY.get(c.get("field") or "payment_rating", "OTHER")
        groups.setdefault(cat, []).append(correction_line(c))
    return [{"category": k, "name": NAMES.get(k, "Other"), "lines": groups[k]}
            for k in list(ORDER) + ["OTHER"] if k in groups]
