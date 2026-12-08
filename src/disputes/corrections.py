"""R-56 correction propagation and correction tracker (docs/product/roadmap-2026-12.md §4).

On final approval of MODIFY or DELETE (the package is written), one Correction per CRA the account is
furnished to (R-55 EV-FURNISHING; the sending CRA alone when the SoR has no furnishing record):
- the CRA that sent the dispute: channel ACDV_RESPONSE (the existing response package);
- every other CRA: channel AUD_STUB, a placeholder AUD record (schema placeholder-aud-0.1, never sent);
plus one SOR_UPDATE_INSTRUCTION for the client's system of record (what to change, which months,
effective cycle). VERIFY and OUT_OF_SCOPE create none.

States: GENERATED -> CONFIRMED_NEXT_CYCLE or MISMATCH_NEXT_CYCLE (R-57); CANCELLED only with a
supervisor or admin reason of at least 10 characters when the case is reopened (R-20 reopen). Every
create and transition is an audit event. ALL SYNTHETIC: nothing here is sent anywhere.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timezone

from disputes import reference
from disputes.audit.chain import append_event
from disputes.domain import ActorType

AUD_SCHEMA = "placeholder-aud-0.1"
CHANNELS = ("ACDV_RESPONSE", "AUD_STUB", "SOR_UPDATE_INSTRUCTION")
STATES = ("GENERATED", "CONFIRMED_NEXT_CYCLE", "MISMATCH_NEXT_CYCLE", "CANCELLED")
OPEN_STATES = ("GENERATED", "MISMATCH_NEXT_CYCLE")
OUTCOMES = ("MODIFY", "DELETE")
MIN_REASON = 10
BANNER = "DEMO · Synthetic data only · Not connected to e-OSCAR or any credit bureau · Never enter real personal information"
# R-51: every channel name ends "(not sent)"; the SoR row is an instruction for the client's team.
CHANNEL_LABELS = {"ACDV_RESPONSE": "In the dispute response package (not sent)",
                  "AUD_STUB": "Correction record, placeholder code AUD (not sent)",   # UX review PR #51 item 9
                  "SOR_UPDATE_INSTRUCTION": "Update instruction for your team (not sent)"}
STATE_LABELS = {"GENERATED": "Generated", "CONFIRMED_NEXT_CYCLE": "Confirmed next cycle",
                "MISMATCH_NEXT_CYCLE": "Differs next cycle", "CANCELLED": "Cancelled"}
FIELD_LABELS = {"payment_rating": "payment rating", "account": "account",
                # batch 2 (R-60 / R-61): field names as in the furnishing record
                "account_status": "account status", "date_opened": "date opened", "date_closed": "date closed",
                "date_paid": "date paid", "dofd": "date of first delinquency",
                "current_balance": "current balance", "amount_past_due": "amount past due"}
# Which investigated category a corrected field belongs to (UX-MC.4: corrections grouped by category).
FIELD_CATEGORY = {"payment_rating": "PAYMENT_HISTORY", "account_status": "ACCOUNT_STATUS",
                  "date_opened": "ACCOUNT_STATUS", "date_closed": "ACCOUNT_STATUS", "date_paid": "ACCOUNT_STATUS",
                  "dofd": "ACCOUNT_STATUS", "current_balance": "BALANCE", "amount_past_due": "BALANCE"}
STATUS_FIELDS = ("account_status", "date_opened", "date_closed", "date_paid", "dofd")
DATE_FIELDS = ("date_opened", "date_closed", "date_paid", "dofd")
MONEY_FIELDS = ("current_balance", "amount_past_due")
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def value_words(field: str | None, v) -> str:
    """A corrected or reported value in plain words, by field: a placeholder status label, a date as
    '14 Aug 2026', a blank date as 'blank', integer cents as '$5,589.00'. Payment ratings are worded by
    rating_labels.rating_words (UXF-5); anything unreadable is shown as it is."""
    f = field or "payment_rating"
    if f == "payment_rating":
        from disputes.rating_labels import rating_words
        return rating_words(v)
    if f in DATE_FIELDS:
        if v is None or v == "":
            return "blank"
        try:
            d = date.fromisoformat(str(v))
            return f"{d.day} {_MON[d.month - 1]} {d.year}"
        except ValueError:
            return str(v)
    if f in MONEY_FIELDS:
        if v is None or v == "":
            return "—"
        try:
            from disputes.rules.balance import money
            return money(int(str(v)))
        except ValueError:
            return str(v)
    if f == "account_status":
        if v is None or v == "":
            return "—"
        try:
            ent = {e["code"]: e for e in reference.load("account_status_map")["entries"] if e.get("kind") == "STATUS"}
        except Exception:  # noqa: BLE001 - words are display only; fall back to the code
            ent = {}
        return ent.get(v, {}).get("label") or str(v)
    return "—" if v is None or v == "" else str(v)
FURNISHING_MISSING = "Other bureaus unknown: furnishing record missing"


def has_furnishing(evidence: list[dict]) -> bool:
    return any(e.get("evidence_id") == "EV-FURNISHING" for e in evidence or ())


class CorrectionError(ValueError):
    def __init__(self, msg: str, field: str | None = None):
        super().__init__(msg)
        self.field = field


def cra_display(label: str | None) -> str:
    """UI text for a CRA label, from the one mapping table (cra_labels, verified=false)."""
    for e in reference.load("cra_labels")["entries"]:
        if e["label"] == label:
            return e["display"]
    return label or "Unknown bureau"


def furnished_to(evidence: list[dict], sending_cra: str | None) -> list[str]:
    """CRAs from EV-FURNISHING (R-55), always including the sending CRA."""
    ev = next((e for e in evidence or () if e.get("evidence_id") == "EV-FURNISHING"), None)
    cras = set((ev or {}).get("content", {}).get("furnished_to") or ())
    if sending_cra:
        cras.add(sending_cra)
    return sorted(cras)


def _cycle_day(evidence: list[dict]) -> int | None:
    acct = next((e for e in evidence or () if e.get("evidence_id") == "EV-ACCOUNT"), None)
    d = (acct or {}).get("content", {}).get("cycle_day")
    return d if isinstance(d, int) and 1 <= d <= 28 else None


def next_cycle(after: date, cycle_day: int | None) -> tuple[str, date]:
    """(YYYY-MM, expected file date) of the first reporting cycle after `after`. Without a cycle day
    the month end is assumed (stated in the UI as 'expected')."""
    y, m = after.year, after.month
    for _ in range(2):
        day = cycle_day or calendar.monthrange(y, m)[1]
        d = date(y, m, min(day, calendar.monthrange(y, m)[1]))
        if d > after:
            return f"{y:04d}-{m:02d}", d
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    raise AssertionError("unreachable")


def changes_for(outcome: str, corrections: list[dict]) -> list[dict]:
    if outcome == "DELETE":
        return [{"field": "account", "month": None, "from": "reported", "to": "deleted"}]
    return [{"field": c.get("field") or "payment_rating", "month": c.get("month"),
             "from": c.get("reported"), "to": c.get("corrected")} for c in corrections or []]


def create_for_package(conn, *, case: dict, pkg: dict, evidence: list[dict], actor_id: str, actor_role: str,
                       now: datetime | None = None) -> list[dict]:
    """Called inside the finalise transaction after PACKAGE_WRITTEN. Returns the rows created."""
    outcome = pkg.get("outcome")
    if outcome not in OUTCOMES:
        return []
    now = now or datetime.now(timezone.utc)
    t, cid, ver = case["tenant_id"], case["case_id"], pkg["package_version"]
    changes = changes_for(outcome, pkg.get("corrections") or [])
    cycle, expected = next_cycle(now.date(), _cycle_day(evidence))
    acct = case.get("account_number") or ""
    rows = []
    for cra in furnished_to(evidence, case.get("cra")):
        channel = "ACDV_RESPONSE" if cra == case.get("cra") else "AUD_STUB"
        if channel == "ACDV_RESPONSE":
            record = {"package_version": ver, "control_number": case.get("control_number")}
        else:
            record = {"synthetic": True, "banner": BANNER, "heading": "NOT SENT", "schema_version": AUD_SCHEMA,
                      "schema_status": "placeholder", "cra": cra, "account_number": acct,
                      "account_last4": acct[-4:], "action": "DELETE" if outcome == "DELETE" else "MODIFY",
                      "changes": changes, "related_control_number": case.get("control_number"),
                      "effective_cycle": cycle}
        rows.append(_insert(conn, t, cid, ver, cra, channel, outcome, changes, record, cycle, expected,
                            actor_id, actor_role))
    months = sorted({c["month"] for c in changes if c.get("month")})
    missing = not has_furnishing(evidence)
    if missing:   # PM review of #35: a possible under-correction is made visible and audited
        append_event(conn, tenant_id=t, case_id=cid, event_type="CORRECTION_FURNISHING_UNKNOWN",
                     actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=actor_role,
                     payload={"package_version": ver, "corrected_cras": [case.get("cra")], "warning": FURNISHING_MISSING})
    sor = {"furnishing_missing": missing,"synthetic": True, "heading": "Instruction for your team (not sent)", "account_last4": acct[-4:],
           "what": ("Close and stop reporting the account" if outcome == "DELETE"
                    else "; ".join(f"{c['month']} {FIELD_LABELS.get(c['field'], c['field'])}: "
                                   + (f"{c['from']} to {c['to']}" if c['field'] == "payment_rating" else
                                      f"{value_words(c['field'], c['from'])} to {value_words(c['field'], c['to'])}")
                                   for c in changes)),
           "months": months, "effective_cycle": cycle, "expected_file_date": expected.isoformat(),
           "cras": furnished_to(evidence, case.get("cra"))}
    rows.append(_insert(conn, t, cid, ver, None, "SOR_UPDATE_INSTRUCTION", outcome, changes, sor, cycle, expected,
                        actor_id, actor_role))
    return rows


def _insert(conn, t, cid, ver, cra, channel, outcome, changes, record, cycle, expected, actor_id, actor_role) -> dict:
    from disputes.audit.chain import canonical
    corr_id = f"COR-{cid}-v{ver}-{cra or 'SOR'}"
    row = conn.execute(
        "INSERT INTO cra_corrections (correction_id, tenant_id, case_id, package_version, cra, channel, outcome, "
        "changes, record, effective_cycle, expected_file_date, state_by, state_role) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s) RETURNING *",
        (corr_id, t, cid, ver, cra, channel, outcome, canonical(changes), canonical(record), cycle, expected,
         actor_id, actor_role)).fetchone()
    append_event(conn, tenant_id=t, case_id=cid, event_type="CORRECTION_GENERATED", actor_type=ActorType.HUMAN,
                 actor_id=actor_id, actor_role=actor_role,
                 payload={"correction_id": corr_id, "package_version": ver, "cra": cra, "channel": channel,
                          "outcome": outcome, "changes": changes, "effective_cycle": cycle})
    return dict(row)


def set_state(conn, *, tenant_id: str, correction_id: str, state: str, actor_type: ActorType, actor_id: str,
              actor_role: str | None = None, reason: str = "", detail: dict | None = None) -> dict:
    """One audited transition. CANCELLED needs a reason of at least 10 characters (caller checks the role)."""
    if state not in STATES:
        raise CorrectionError(f"unknown correction state {state!r}")
    reason = (reason or "").strip()
    if state == "CANCELLED" and len(reason) < MIN_REASON:
        raise CorrectionError(f"Cancelling a correction needs a reason of at least {MIN_REASON} characters.",
                              field="reason_text")
    cur = conn.execute("SELECT * FROM cra_corrections WHERE tenant_id = %s AND correction_id = %s FOR UPDATE",
                       (tenant_id, correction_id)).fetchone()
    if cur is None:
        raise CorrectionError("no such correction")
    if cur["state"] == "CANCELLED" or cur["state"] == state:
        return dict(cur)
    row = conn.execute(
        "UPDATE cra_corrections SET state = %s, state_at = now(), state_by = %s, state_role = %s, state_reason = %s "
        "WHERE tenant_id = %s AND correction_id = %s RETURNING *",
        (state, actor_id, actor_role, reason or None, tenant_id, correction_id)).fetchone()
    append_event(conn, tenant_id=tenant_id, case_id=cur["case_id"], event_type="CORRECTION_STATE_CHANGED",
                 actor_type=actor_type, actor_id=actor_id, actor_role=actor_role,
                 payload={"correction_id": correction_id, "from": cur["state"], "to": state, "reason": reason or None,
                          **({"detail": detail} if detail else {})})
    return dict(row)


def cancel_open_for_case(conn, *, tenant_id: str, case_id: str, actor_id: str, actor_role: str, reason: str) -> int:
    """R-56 item 3: a reopened case cancels its open corrections (CONFIRMED ones stay as history)."""
    ids = [r["correction_id"] for r in conn.execute(
        "SELECT correction_id FROM cra_corrections WHERE tenant_id = %s AND case_id = %s AND state = ANY(%s)",
        (tenant_id, case_id, list(OPEN_STATES))).fetchall()]
    for i in ids:
        set_state(conn, tenant_id=tenant_id, correction_id=i, state="CANCELLED", actor_type=ActorType.HUMAN,
                  actor_id=actor_id, actor_role=actor_role, reason=reason)
    return len(ids)


def for_case(conn, *, tenant_id: str, case_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM cra_corrections WHERE tenant_id = %s AND case_id = %s "
        "ORDER BY package_version, channel = 'SOR_UPDATE_INSTRUCTION', channel <> 'ACDV_RESPONSE', cra",
        (tenant_id, case_id)).fetchall()]


def get(conn, *, tenant_id: str, case_id: str, correction_id: str) -> dict | None:
    r = conn.execute("SELECT * FROM cra_corrections WHERE tenant_id = %s AND case_id = %s AND correction_id = %s",
                     (tenant_id, case_id, correction_id)).fetchone()
    return dict(r) if r else None


def tally(rows: list[dict]) -> dict:
    """Current (latest package) CRA rows: bureaus and how many are confirmed next cycle."""
    if not rows:
        return {"bureaus": 0, "confirmed": 0, "unconfirmed": 0, "version": None}
    ver = max(r["package_version"] for r in rows)
    cur = [r for r in rows if r["package_version"] == ver and r["cra"] and r["state"] != "CANCELLED"]
    conf = sum(r["state"] == "CONFIRMED_NEXT_CYCLE" for r in cur)
    return {"bureaus": len(cur), "confirmed": conf, "unconfirmed": len(cur) - conf, "version": ver}


UNCONFIRMED_SQL = ("SELECT case_id, count(*) FILTER (WHERE state = ANY(%s)) AS open_n, count(*) AS n, "
                   "min(expected_file_date) AS expected FROM cra_corrections "
                   "WHERE tenant_id = %s AND cra IS NOT NULL AND state <> 'CANCELLED' GROUP BY case_id "
                   "HAVING count(*) FILTER (WHERE state = ANY(%s)) > 0")


def unconfirmed_by_case(conn, *, tenant_id: str) -> dict[str, dict]:
    """case_id -> {open_n, n, expected} for cases with at least one CRA correction not confirmed."""
    rows = conn.execute(UNCONFIRMED_SQL, (list(OPEN_STATES), tenant_id, list(OPEN_STATES))).fetchall()
    return {r["case_id"]: dict(r) for r in rows}


def overdue(expected: date | None, today: date) -> bool:
    """'Older than one cycle': the cycle the correction should have appeared in has passed."""
    return isinstance(expected, date) and expected < today


def tallies_for_tenant(conn, *, tenant_id: str) -> dict[str, dict]:
    """case_id -> tally() over the latest package's CRA rows, for every case with corrections."""
    rows = conn.execute(
        "SELECT c.case_id, count(*) AS bureaus, count(*) FILTER (WHERE c.state = 'CONFIRMED_NEXT_CYCLE') AS confirmed "
        "FROM cra_corrections c JOIN (SELECT case_id, max(package_version) AS v FROM cra_corrections "
        "WHERE tenant_id = %s GROUP BY case_id) m ON m.case_id = c.case_id AND m.v = c.package_version "
        "WHERE c.tenant_id = %s AND c.cra IS NOT NULL AND c.state <> 'CANCELLED' GROUP BY c.case_id",
        (tenant_id, tenant_id)).fetchall()
    return {r["case_id"]: {"bureaus": r["bureaus"], "confirmed": r["confirmed"]} for r in rows}


def client_summary(conn, *, tenant_id: str, today: date) -> dict:
    """Portal-level counts (not limited by period): cases with corrections waiting for the next cycle, and
    those whose expected cycle has passed unconfirmed ('older than one cycle')."""
    unc = unconfirmed_by_case(conn, tenant_id=tenant_id)
    older = sorted(c for c, u in unc.items() if overdue(u["expected"], today))
    return {"waiting": len(unc), "older": len(older), "waiting_ids": set(unc), "older_ids": set(older)}
