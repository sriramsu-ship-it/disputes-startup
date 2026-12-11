"""R-63 direct-dispute due date and the conditional extension. Pure, deterministic. OWNER: intake.

Every number comes from the `direct_dispute_deadlines` reference table (verified=false, counsel item;
ADR-010: nothing computed from memory). The internal target and AT_RISK / BREACHED states are the R-05 clock
(`intake.clock.compute_clock`) applied to the due date computed here.

- due date = date received + offset, where the table's `day_count` decides the offset:
  DAY_ONE_IS_RECEIPT -> received + (period_days - 1); DAY_AFTER_RECEIPT -> received + period_days.
  Calendar days; a due date on a weekend or holiday is not moved (as R-05, U36).
- extension (recorded only by a person, R-63 item 2): new due = current due + extension_days, allowed only when
  the correspondence that carries the new information arrived on or before the original due date (when the
  table's `extension_requires_info_within_period` is true) and no extension is already recorded.
"""
from __future__ import annotations

from datetime import date, timedelta

from disputes import reference

TABLE = "direct_dispute_deadlines"
RULE_ID = "R-63.DUE_DATE"
EXT_RULE_ID = "R-63.EXTENSION"
RULE_VERSION = "1.0.0"
DAY_COUNTS = ("DAY_ONE_IS_RECEIPT", "DAY_AFTER_RECEIPT")


class DeadlineTableError(ValueError):
    pass


def _entries(table: dict | None = None) -> dict:
    t = table or reference.load(TABLE)
    return {e["key"]: e["value"] for e in t["entries"]}


def table_ref(table: dict | None = None) -> dict:
    """{table, version, verified} for the audit payload (AC-63.1)."""
    t = table or reference.load(TABLE)
    return {"table": t["table_id"], "version": t["table_version"], "verified": t["verified"]}


def _int(v, key: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise DeadlineTableError(f"{TABLE}.{key} must be a positive integer, got {v!r}")
    return v


def due_date(received: date, table: dict | None = None) -> tuple[date, dict]:
    """(due date, rule detail for the audit event). Raises DeadlineTableError on a malformed table (the caller
    escalates: a direct dispute must never get a guessed due date)."""
    if not isinstance(received, date):
        raise ValueError("due_date: `received` must be a date")
    e = _entries(table)
    period = _int(e.get("period_days"), "period_days")
    convention = e.get("day_count")
    if convention not in DAY_COUNTS:
        raise DeadlineTableError(f"{TABLE}.day_count must be one of {DAY_COUNTS}, got {convention!r}")
    offset = period - 1 if convention == "DAY_ONE_IS_RECEIPT" else period
    due = received + timedelta(days=offset)
    return due, {"rule_id": RULE_ID, "rule_version": RULE_VERSION, **table_ref(table),
                 "period_days": period, "day_count": convention, "offset_days": offset,
                 "date_received": received.isoformat(), "due_date": due.isoformat()}


def extension_days(table: dict | None = None) -> int:
    return _int(_entries(table).get("extension_days"), "extension_days")


def extension_check(*, original_due: date, current_due: date, correspondence_received: date,
                    already_extended: bool, table: dict | None = None) -> tuple[date | None, str | None]:
    """(new due date, None) when an extension may be recorded, else (None, reason in plain words)."""
    if already_extended:
        return None, "An extension is already recorded on this case."
    e = _entries(table)
    if e.get("extension_requires_info_within_period", True) and correspondence_received > original_due:
        return None, ("That correspondence arrived after the original due date, so it cannot extend the "
                      "investigation period.")
    return current_due + timedelta(days=extension_days(table)), None


def extension_detail(*, old_due: date, new_due: date, table: dict | None = None) -> dict:
    return {"rule_id": EXT_RULE_ID, "rule_version": RULE_VERSION, **table_ref(table),
            "extension_days": extension_days(table), "old_due_date": old_due.isoformat(),
            "new_due_date": new_due.isoformat()}


def explain(rule: dict | None) -> str:
    """'placeholder: 30 days counting the received date as day 1, not verified' (UX-63.3; UX re-check F1 2026-12-11)
    for the ruler line and export."""
    if not rule:
        return ""
    if rule.get("rule_id") == EXT_RULE_ID:
        n = rule.get("extension_days")
        words = f"extended {n} days"
    else:
        n = rule.get("period_days")
        words = f"{n} days" + (" counting the received date as day 1" if rule.get("day_count") == "DAY_ONE_IS_RECEIPT"
                               else "")
    return f"placeholder: {words}, {'verified' if rule.get('verified') else 'not verified'}"
