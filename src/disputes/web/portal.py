"""Client-portal read model (CLIENT_VIEWER, own tenant only, read-only). OWNER: web agent.

Every query filters by the viewer's own tenant_id; the caller never passes a tenant from the URL.
Account numbers are shown as last 4 only (R-27).

Definition (hardening, STATUS known issue 1; PRD R-40 / R-41): a dispute is **completed** when it is
closed: a response package was written (SUBMITTED_STUB, "responded") or it was closed out of scope
(OUT_OF_SCOPE). These are exactly the cases whose audit export R-41 lets the client download. Every
completed case has exactly one outcome in the outcomes panel: its final outcome, or "Out of scope"
for a case closed out of scope by the pipeline (which sets no final_outcome). So the outcomes panel
always sums to the "completed" tile (tested).
"""
from __future__ import annotations

from datetime import date

from disputes.demo import labels as demo_labels
from disputes.web.pii import mask_account
from disputes.web.views import COMPLETED_STATES, OPEN_STATES, UNCOUNTED_STATES


# Client-facing status (PRD v1.3 §6.1 Q11): a headline, plus one plain-English line under "In review".
# The audit export keeps the internal states unchanged. An open handoff (R-42) overrides the headline:
# "Needs your action".
CLIENT_HEADLINE = {
    "RECEIVED": "Received", "CLASSIFIED": "Received", "INVESTIGATING": "Received",
    "DRAFT_READY": "In review", "IN_REVIEW": "In review", "ESCALATED": "In review",
    "AWAITING_SECOND_APPROVAL": "In review", "APPROVED": "In review",
    "SUBMITTED_STUB": "Response ready (not sent)", "OUT_OF_SCOPE": "Out of scope: returned to you",
    "ATTACHED": "Joined another dispute",   # PM ruling 2026-12-11: not counted; the joined case is the dispute
}
NEEDS_ACTION = "Needs your action"
CLIENT_HEADLINE_ORDER = (NEEDS_ACTION, "Received", "In review", "Response ready (not sent)", "Out of scope: returned to you")
_STEP = {"DRAFT_READY": "Waiting for an analyst", "IN_REVIEW": "Analyst review",
         "AWAITING_SECOND_APPROVAL": "Waiting for a second supervisor approval",
         "APPROVED": "Approved; response being prepared"}
_REASON_TEXT = {
    "INTAKE_INVALID": "the request is incomplete", "DOC_UNREADABLE": "a document could not be read",
    "BREACHED": "past the bureau due date", "CLASS_CONFLICT": "the dispute type is unclear",
    "ID_FRAUD_SUSPECTED": "possible identity fraud", "MULTI_ISSUE": "more than one issue disputed",
    "MONTHS_UNDETERMINED": "disputed months unclear", "EVIDENCE_MISSING": "records missing",
    "EVIDENCE_CONFLICT": "evidence conflict", "CLAIM_UNRESOLVED": "a consumer claim needs review",
    "QUOTE_UNLOCATED": "a consumer claim needs review", "UNADDRESSED_CLAIM": "a consumer claim needs review",
    "DRAFT_INVALID": "the draft response needs rewriting", "LLM_UNAVAILABLE": "automatic drafting unavailable",
    "SYSTEM_ERROR": "a processing error (no outcome proposed)",
    "BLOCKED_ACCOUNT": "an identity-theft block on the account",
}


def client_status(state: str, escalation_reasons=(), handoff: dict | None = None) -> tuple[str, str | None]:
    """(headline, detail) for the client portal. An open R-42 handoff wins."""
    if handoff:
        from disputes.handoff import REASON_LABELS
        return NEEDS_ACTION, REASON_LABELS.get(handoff["reason"], "Needs a decision from you")
    head = CLIENT_HEADLINE.get(state, "In review")
    if state == "ESCALATED":
        why = []
        for r in escalation_reasons or ():
            t = _REASON_TEXT.get(r, "needs a supervisor's review")
            if t not in why:
                why.append(t)
        return head, "Escalated to a supervisor" + (": " + ", ".join(why) if why else "")
    return head, _STEP.get(state)


# The outcome shown for a completed case (see the module docstring).
OUTCOME_SQL = ("COALESCE(final_outcome, CASE WHEN state = 'OUT_OF_SCOPE' THEN 'OUT_OF_SCOPE' END, "
               "'UNKNOWN')")
COMPLETED_DEFINITION = ("Completed = closed: we sent the response (submitted) or closed the dispute as out of "
                        "scope. Each completed dispute is counted once under its outcome.")


def _open_handoffs(conn, tenant_id: str) -> dict[str, dict]:
    return {r["case_id"]: dict(r) for r in conn.execute(
        "SELECT * FROM client_handoffs WHERE tenant_id = %s AND closed_at IS NULL", (tenant_id,)).fetchall()}


# ---------------------------------------------------------------- R-40 period selector
def current_period() -> str:
    from disputes.web.views import local_today
    return local_today().strftime("%Y-%m")


def period_options(n: int = 12) -> list[tuple[str, str]]:
    from disputes.web.views import local_today
    t = local_today()
    y, m = t.year, t.month
    out = []
    for _ in range(n):
        out.append((f"{y:04d}-{m:02d}", date(y, m, 1).strftime("%B %Y")))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out + [("all", "All time")]


def parse_period(p: str | None) -> tuple[str, date | None, date | None]:
    """'YYYY-MM' -> (key, first day, first day of next month); 'all' -> no bounds; bad or empty -> current month."""
    if p == "all":
        return "all", None, None
    try:
        y, m = (int(x) for x in (p or "").split("-"))
        start = date(y, m, 1)
    except (ValueError, TypeError):
        return parse_period(current_period())
    end = date(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return f"{y:04d}-{m:02d}", start, end


def _period_sql(start, end) -> tuple[str, list]:
    if start is None:
        return "", []
    return " AND date_received >= %s AND date_received < %s", [start, end]


def dashboard(conn, *, tenant_id: str, period: str | None = "all") -> dict:
    """R-40 counts for cases received in the period ('all' by default here; the page defaults to this month).
    Every count reconciles with case_list(period=...) for the same period (tested)."""
    key, start, end = parse_period(period)
    where, args = _period_sql(start, end)
    rows = conn.execute(
        f"SELECT case_id, state, clock_state, {OUTCOME_SQL} AS o FROM cases WHERE tenant_id = %s{where} "
        "AND NOT (state = ANY(%s))",       # PM ruling 2026-12-11: an ATTACHED follow-up is part of the joined dispute
        [tenant_id, *args, UNCOUNTED_STATES]).fetchall()
    handoffs = _open_handoffs(conn, tenant_id)
    by_state: dict[str, int] = {}
    by_outcome: dict[str, int] = {}
    sla = {"ON_TRACK": 0, "AT_RISK": 0, "BREACHED": 0}
    by_status: dict[str, int] = {}
    for r in rows:
        by_state[r["state"]] = by_state.get(r["state"], 0) + 1
        if r["state"] in COMPLETED_STATES:
            by_outcome[r["o"]] = by_outcome.get(r["o"], 0) + 1
        elif r["state"] in OPEN_STATES and r["clock_state"] in sla:
            sla[r["clock_state"]] += 1
        h = NEEDS_ACTION if r["case_id"] in handoffs else CLIENT_HEADLINE.get(r["state"], "In review")
        by_status[h] = by_status.get(h, 0) + 1
    total = len(rows)
    return {"total": total, "open": sum(by_state.get(s, 0) for s in OPEN_STATES), "period": key,
            "by_status": [(h, by_status[h]) for h in CLIENT_HEADLINE_ORDER if h in by_status],
            "needs_action": by_status.get(NEEDS_ACTION, 0),
            "completed_definition": COMPLETED_DEFINITION,
            "completed": sum(by_state.get(s, 0) for s in COMPLETED_STATES),
            "by_state": by_state, "by_outcome": by_outcome, "sla": sla}


def needs_action(conn, *, tenant_id: str) -> list[dict]:
    """R-42: every open handoff for the tenant, soonest bureau due date first (not limited by period)."""
    from disputes.handoff import REASON_LABELS
    from disputes.web.views import due_days_text
    rows = conn.execute(
        "SELECT h.case_id, h.reason, h.reason_text, h.cra_due_date, h.opened_at, c.control_number, c.cra, c.clock_state, "
        "c.account_number FROM client_handoffs h JOIN cases c ON c.case_id = h.case_id AND c.tenant_id = h.tenant_id "
        "WHERE h.tenant_id = %s AND h.closed_at IS NULL ORDER BY h.cra_due_date ASC NULLS LAST, h.case_id",
        (tenant_id,)).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        r["account"] = mask_account(r.pop("account_number"))
        r["reason_label"] = REASON_LABELS.get(r["reason"], r["reason"])
        r["days_text"] = due_days_text(r["cra_due_date"])
        out.append(r)
    return out


def case_list(conn, *, tenant_id: str, limit: int = 500, period: str | None = "all",
              corr: str | None = None, channel: str | None = None) -> list[dict]:
    """`corr` = 'waiting' or 'older' lists only cases with unconfirmed corrections (R-56, any period)."""
    from disputes import corrections as co
    if corr in ("waiting", "older"):
        period = "all"
    _, start, end = parse_period(period)
    where, args = _period_sql(start, end)
    rows = conn.execute(
        "SELECT case_id, control_number, cra, account_number, date_received, internal_target_date, channel, "
        f"response_due_date, clock_state, state, final_outcome, escalation_reasons, {OUTCOME_SQL} AS shown_outcome "
        f"FROM cases WHERE tenant_id = %s{where} AND NOT (state = ANY(%s)) "
        "ORDER BY (case_id IN (SELECT case_id FROM client_handoffs WHERE tenant_id = %s AND closed_at IS NULL)) DESC, "
        "(state = ANY(%s)) DESC, response_due_date ASC NULLS LAST, case_id LIMIT %s",
        [tenant_id, *args, UNCOUNTED_STATES, tenant_id, OPEN_STATES, limit]).fetchall()
    handoffs = _open_handoffs(conn, tenant_id)
    tallies = co.tallies_for_tenant(conn, tenant_id=tenant_id)
    keep = None
    if corr in ("waiting", "older"):
        from disputes.web.views import local_today
        summ = co.client_summary(conn, tenant_id=tenant_id, today=local_today())
        keep = summ["waiting_ids"] if corr == "waiting" else summ["older_ids"]
    out = []
    for r in rows:
        if keep is not None and r["case_id"] not in keep:
            continue
        if channel == "DIRECT" and r["channel"] != "DIRECT":        # UX-63.1 "Direct only" chip
            continue
        r = dict(r)
        t = tallies.get(r["case_id"])
        r["corrections"] = f"{t['bureaus']} bureau{'s' if t['bureaus'] != 1 else ''}, {t['confirmed']} confirmed" if t else None
        r["account"] = mask_account(r.pop("account_number"))
        r["completed"] = r["state"] in COMPLETED_STATES
        r["outcome"] = r.pop("shown_outcome") if r["completed"] else None
        r["status"], r["status_detail"] = client_status(r["state"], r.pop("escalation_reasons"),
                                                        handoffs.get(r["case_id"]))
        r["needs_action"] = r["case_id"] in handoffs
        out.append(r)
    return demo_labels.with_labels(conn, tenant_id=tenant_id, rows=out)


def case_summary(conn, *, tenant_id: str, case_id: str) -> dict | None:
    r = conn.execute(
        "SELECT case_id, control_number, cra, account_number, date_received, internal_target_date, channel, "
        f"intake_route, response_due_date, clock_state, state, final_outcome, escalation_reasons, attached_to_case_id, "
        f"{OUTCOME_SQL} AS shown_outcome FROM cases WHERE tenant_id = %s AND case_id = %s",
        (tenant_id, case_id)).fetchone()
    if r is None:
        return None
    r = dict(r)
    r["account"] = mask_account(r.pop("account_number"))
    r["completed"] = r["state"] in COMPLETED_STATES
    r["outcome"] = r.pop("shown_outcome") if r["completed"] else None
    from disputes.handoff import open_for
    h = open_for(conn, tenant_id=tenant_id, case_id=case_id)
    r["status"], r["status_detail"] = client_status(r["state"], r.pop("escalation_reasons"), h)
    r["handoff"] = h
    r["demo"] = demo_labels.label_for(conn, tenant_id=tenant_id, case_id=case_id)
    if r["channel"] == "DIRECT":            # PM ruling 2026-12-08 (1): the client sees the consumer's initials only
        from disputes.db import repo
        from disputes.domain import ArtifactKind
        from disputes.web import direct_view as dv
        art = repo.latest_artifact(conn, tenant_id=tenant_id, case_id=case_id, kind=ArtifactKind.DISPUTE)
        r["consumer_initials"] = dv.client_initials(((art or {}).get("data") or {}).get("consumer_contact"))
        r["route_words"] = dv.route_words(r.get("intake_route"))
    return r


def client_timeline(entries: list[dict]) -> list[dict]:
    """The views.timeline(client_view=True) entries mapped to client headlines; moves that do not
    change the headline are dropped."""
    out = []
    for e in entries:
        frm, to = CLIENT_HEADLINE.get(e.get("from") or "", None), CLIENT_HEADLINE.get(e.get("to") or "", "In review")
        if frm == to:
            continue
        out.append({**e, "from_status": frm, "to_status": to})
    return out


def raised_alert_items(conn, *, tenant_id: str) -> list[dict]:
    """R-57: open re-reporting alerts a supervisor raised with the client (Needs your action items)."""
    from disputes import corrections as co
    from disputes.cycle import raised_for_client
    from disputes.web.views import _day, month_words
    out = []
    for a in raised_for_client(conn, tenant_id=tenant_id):
        cra = co.cra_display(a["cra"])
        if a["kind"] == "BLOCKED_DATA":     # R-62 design note: client item wording
            what = (f"Blocked data refurnished: account {mask_account(a['account_number'])} appears in your "
                    f"{_day(a['file_date'])} file to {cra} despite an active identity-theft block. Remove it from "
                    f"your next furnishing file.")
        elif a["kind"] == "REAPPEARED":
            what = f"Re-reporting: account reappears for {cra} in the {_day(a['file_date'])} file after deletion."
        else:
            from disputes.web.views import _field_words, field_value_words
            found = field_value_words(a.get("field"), a["found"]) if a["found"] != "not in file" else "missing"
            what = (f"Re-reporting: {month_words(a['month'])}{_field_words(a.get('field'))} still reported {found} "
                    f"to {cra} in the {_day(a['file_date'])} file. "
                    f"Expected {field_value_words(a.get('field'), a['expected'])}.")
        out.append({"case_id": a["case_id"], "account": mask_account(a["account_number"]), "what": what,
                    "blocked": a["kind"] == "BLOCKED_DATA",
                    "text": a["raised_text"], "meta": f"Raised {_day(a['raised_at'])} · next check after the next cycle"})
    return out
