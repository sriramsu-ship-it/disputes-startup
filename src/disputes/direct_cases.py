"""R-63 direct disputes and R-66 cross-channel links: persistence and rules around a case. ALL DATA SYNTHETIC.

- Cross-channel duplicate match (R-66 item 3, AC-63.2): an ACDV and a DIRECT dispute on the same account with a
  shared category, received within `cfg.cross_channel_window_days` (default 90) of each other in either order, are
  linked (`case_links`, kind CROSS_CHANNEL) with an audit event on BOTH case chains. The link is what R-64's
  SUBSTANTIALLY_SAME proposal will read; nothing here proposes or decides anything.
- Follow-up correspondence (PM ruling 2026-12-08 (2)): a DIRECT letter that quotes our reference of an earlier
  DIRECT case on the same account is attached to that case while it is open (`case_correspondence`, audited), or,
  once the earlier case is closed, opens a new case linked FOLLOW_UP_AFTER_CLOSE.
- Conditional extension (R-63 item 2): recorded only by a SPECIALIST or SUPERVISOR, at most once per case, only for
  correspondence received on or before the original due date (`intake.direct.extension_check`).

Every write here appends its audit event in the same transaction (ADR-003). Callers pass `tenant_id` on every call
and every statement filters by it (ADR-008).
"""
from __future__ import annotations

from datetime import date, datetime

from disputes.audit.chain import append_event
from disputes.db import repo
from disputes.domain import ActorType, CaseState as S, Role, to_jsonable

CHANNEL_ACDV, CHANNEL_DIRECT = "ACDV", "DIRECT"
CROSS_RULE_ID = "R-66.CROSS_CHANNEL"
FOLLOW_RULE_ID = "R-63.FOLLOW_UP"
RULE_VERSION = "1.0.0"
# "Closed" for the follow-up ruling: a decision has been approved or submitted, or the case left scope.
# PM question (HANDOFFS 2026-12-08): R-65's results letter will be the real close for a DIRECT case.
CLOSED_STATES = (S.APPROVED.value, S.SUBMITTED_STUB.value, S.OUT_OF_SCOPE.value)
ROUTE_WORDS = {"MAIL_SCAN": "mail scan", "UPLOAD": "upload", "EMAIL": "email"}
EXTENSION_ROLES = (Role.SPECIALIST, Role.SUPERVISOR)
OPEN_ROLES = (Role.SPECIALIST, Role.SUPERVISOR)       # whose viewing counts as "a reviewer opened it"
MIN_REASON = 10


class DirectError(ValueError):
    def __init__(self, msg: str, field: str | None = None):
        super().__init__(msg)
        self.field = field


class DirectForbidden(PermissionError):
    pass


def _as_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        try:
            return date.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return None


def _cats(v) -> set[str]:
    if isinstance(v, str):
        v = [x for x in v.strip("{}").split(",") if x]
    return {str(x) for x in (v or ())}


# ---------------------------------------------------------------- R-66 cross-channel match (pure)
def cross_channel_matches(*, channel: str, received: date | None, categories, prior_cases: list[dict],
                          window_days: int) -> list[dict]:
    """Prior cases (repo.prior_cases_for_account rows, same account) on the OTHER channel of the ACDV/DIRECT pair
    whose categories intersect `categories` and whose received date is within `window_days` of `received`, in
    either direction (inclusive). Returns [{case, shared, days_apart}] nearest first. Cases without categories
    (not classified) or without a parseable date never match; an unknown channel matches nothing."""
    pair = {CHANNEL_ACDV, CHANNEL_DIRECT}
    want = _cats(categories)
    if channel not in pair or received is None or not want or window_days < 0:
        return []
    out = []
    for pc in prior_cases or ():
        other = pc.get("channel")
        if other not in pair or other == channel:
            continue
        d = _as_date(pc.get("date_received"))
        if d is None:
            continue
        apart = abs((received - d).days)
        shared = sorted(want & _cats(pc.get("categories")))
        if apart <= window_days and shared:
            out.append({"case": pc, "shared": shared, "days_apart": apart})
    out.sort(key=lambda m: (m["days_apart"], str(m["case"].get("case_id"))))
    return out


# ---------------------------------------------------------------- links
def link(conn, *, tenant_id: str, case_id: str, linked_case_id: str, kind: str, rule_id: str, basis: dict,
         actor_id: str = "system:pipeline") -> dict | None:
    """Store one link (idempotent) and write the event on both case chains. Returns the row, or None if it existed."""
    event = {"CROSS_CHANNEL": "CROSS_CHANNEL_LINKED", "FOLLOW_UP_AFTER_CLOSE": "FOLLOW_UP_LINKED"}[kind]
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO case_links (tenant_id, case_id, linked_case_id, kind, rule_id, rule_version, basis) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT (tenant_id, case_id, linked_case_id, kind) DO NOTHING "
            "RETURNING *", (tenant_id, case_id, linked_case_id, kind, rule_id, RULE_VERSION,
                            _json(basis))).fetchone()
        if row is None:
            return None
        payload = {"rule_id": rule_id, "rule_version": RULE_VERSION, "kind": kind, "link_id": row["link_id"],
                   "basis": basis}
        for this, other, role in ((case_id, linked_case_id, "later"), (linked_case_id, case_id, "earlier")):
            append_event(conn, tenant_id=tenant_id, case_id=this, event_type=event, actor_type=ActorType.SYSTEM,
                         actor_id=actor_id, actor_role=None,
                         payload=to_jsonable({**payload, "linked_case_id": other, "this_case_is": role}))
        return row


def _json(v) -> str:
    from disputes.audit.chain import canonical
    return canonical(to_jsonable(v))


def links_for(conn, *, tenant_id: str, case_id: str) -> list[dict]:
    """Every link touching the case, read in both directions, with the other case's facts. Oldest link first."""
    rows = conn.execute(
        "SELECT l.link_id, l.kind, l.rule_id, l.rule_version, l.basis, l.created_at, "
        "CASE WHEN l.case_id = %s THEN l.linked_case_id ELSE l.case_id END AS other_case_id "
        "FROM case_links l WHERE l.tenant_id = %s AND (l.case_id = %s OR l.linked_case_id = %s) ORDER BY l.link_id",
        (case_id, tenant_id, case_id, case_id)).fetchall()
    out = []
    for r in rows:
        o = conn.execute("SELECT case_id, channel, cra, intake_route, date_received, state, proposed_outcome, "
                         "final_outcome, categories, updated_at FROM cases WHERE tenant_id = %s AND case_id = %s",
                         (tenant_id, r["other_case_id"])).fetchone()
        if o is not None:
            out.append({**dict(r), "other": dict(o)})
    return out


def link_between(conn, *, tenant_id: str, case_id: str, other_case_id: str) -> dict | None:
    for lk in links_for(conn, tenant_id=tenant_id, case_id=case_id):
        if lk["other_case_id"] == other_case_id:
            return lk
    return None


# ---------------------------------------------------------------- follow-up correspondence (ruling (2))
def find_follow_up_target(conn, *, tenant_id: str, dispute) -> tuple[dict | None, str | None]:
    """(earlier case, None) when the letter quotes our reference (letter reference or case ID) of a DIRECT case on
    the same account; else (None, reason in words) when a reference was quoted but does not qualify; (None, None)
    when no reference was quoted."""
    ref = getattr(dispute, "follow_up_to", None)
    if not ref:
        return None, None
    case = repo.find_case_by_control_number(conn, tenant_id=tenant_id, control_number=ref)
    if case is None:
        case = conn.execute("SELECT * FROM cases WHERE tenant_id = %s AND case_id = %s", (tenant_id, ref)).fetchone()
    if case is None:
        return None, "no case with the quoted reference"
    if case["channel"] != CHANNEL_DIRECT:
        return None, "the quoted reference is not a direct dispute"
    acct = (getattr(dispute, "account_number", None) or "").strip()
    if not acct or acct != (case.get("account_number") or ""):
        return None, "the quoted reference is for a different account"
    return case, None


def attach_correspondence(conn, *, tenant_id: str, case: dict, dispute, actor_id: str = "system:pipeline") -> dict | None:
    """Attach a follow-up letter to an open case. Returns the row, or None for a re-delivery of the same letter."""
    atts = [{"attachment_id": str(a.attachment_id), "file_name": str(a.file_name or ""),
             "media_type": str(a.media_type or ""), "page_count": a.page_count if isinstance(a.page_count, int) else 0,
             "sha256": str(a.sha256 or ""), "extracted_text": str(a.extracted_text or "").replace("\x00", "")}
            for a in getattr(dispute, "attachments", None) or ()]
    received = _as_date(getattr(dispute, "date_received", None))
    if received is None:
        raise DirectError("follow-up letter has no received date")
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO case_correspondence (tenant_id, case_id, letter_reference, intake_route, date_received, "
            "raw_payload_sha256, attachments, portal_text) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s) "
            "ON CONFLICT (tenant_id, case_id, raw_payload_sha256) DO NOTHING RETURNING *",
            (tenant_id, case["case_id"], getattr(dispute, "control_number", None),
             getattr(dispute, "intake_route", None) if getattr(dispute, "intake_route", None) in ROUTE_WORDS else None,
             received, dispute.raw_payload_sha256, _json(atts), getattr(dispute, "free_text", None))).fetchone()
        if row is None:
            return None
        append_event(conn, tenant_id=tenant_id, case_id=case["case_id"], event_type="CORRESPONDENCE_RECEIVED",
                     actor_type=ActorType.SYSTEM, actor_id=actor_id, actor_role=None,
                     payload=to_jsonable({"rule_id": FOLLOW_RULE_ID, "rule_version": RULE_VERSION,
                                          "corr_id": row["corr_id"], "letter_reference": row["letter_reference"],
                                          "quoted_reference": getattr(dispute, "follow_up_to", None),
                                          "date_received": received, "intake_route": row["intake_route"],
                                          "raw_payload_sha256": dispute.raw_payload_sha256,
                                          "case_state": case["state"],
                                          "attachments": [{"attachment_id": a["attachment_id"], "sha256": a["sha256"]}
                                                          for a in atts]}))
        return row


def correspondence_for(conn, *, tenant_id: str, case_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM case_correspondence WHERE tenant_id = %s AND case_id = %s ORDER BY date_received, corr_id",
        (tenant_id, case_id)).fetchall()]


def unread(conn, *, tenant_id: str, case_id: str) -> list[dict]:
    return [c for c in correspondence_for(conn, tenant_id=tenant_id, case_id=case_id) if c["opened_at"] is None]


def get_correspondence(conn, *, tenant_id: str, case_id: str, corr_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM case_correspondence WHERE tenant_id = %s AND case_id = %s AND corr_id = %s",
                     (tenant_id, case_id, corr_id)).fetchone()
    return dict(r) if r else None


def open_correspondence(conn, *, tenant_id: str, case_id: str, corr_id: int, actor_id: str, role: Role) -> dict | None:
    """A reviewer viewing a correspondence item marks it opened (first time only, audited). Other roles only read."""
    with conn.transaction():
        c = conn.execute("SELECT * FROM case_correspondence WHERE tenant_id = %s AND case_id = %s AND corr_id = %s "
                         "FOR UPDATE", (tenant_id, case_id, corr_id)).fetchone()
        if c is None:
            return None
        if c["opened_at"] is None and role in OPEN_ROLES:
            c = conn.execute("UPDATE case_correspondence SET opened_by = %s, opened_role = %s, opened_at = now() "
                             "WHERE tenant_id = %s AND corr_id = %s RETURNING *",
                             (actor_id, role.value, tenant_id, corr_id)).fetchone()
            append_event(conn, tenant_id=tenant_id, case_id=case_id, event_type="CORRESPONDENCE_OPENED",
                         actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=role.value,
                         payload={"corr_id": corr_id, "rule_id": FOLLOW_RULE_ID})
        return dict(c)


# ---------------------------------------------------------------- R-63 item 2: conditional extension
def extension_for(conn, *, tenant_id: str, case_id: str) -> dict | None:
    r = conn.execute("SELECT * FROM due_date_extensions WHERE tenant_id = %s AND case_id = %s",
                     (tenant_id, case_id)).fetchone()
    return dict(r) if r else None


def extension_eligible(conn, case: dict) -> tuple[list[dict], str | None]:
    """(correspondence items that may carry an extension, newest first; None) or ([], why not in words)."""
    if case.get("channel") != CHANNEL_DIRECT:
        return [], "Only a direct dispute can be extended."
    if case.get("state") in CLOSED_STATES:
        return [], "The case is closed."
    if extension_for(conn, tenant_id=case["tenant_id"], case_id=case["case_id"]):
        return [], "An extension is already recorded on this case."
    due = _as_date(case.get("response_due_date"))
    items = [c for c in correspondence_for(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
             if due is not None and c["date_received"] <= due]
    if not items:
        return [], "No correspondence arrived on or before the due date."
    return sorted(items, key=lambda c: (c["date_received"], c["corr_id"]), reverse=True), None


def record_extension(conn, *, tenant_id: str, case_id: str, corr_id, reason: str, actor_id: str, role: Role,
                     cfg, now: datetime, expected_version: int | None = None) -> dict:
    """Move the due date by the table's extension days. Audited DUE_DATE_EXTENDED with the old and new dates and the
    table version. Raises DirectForbidden (role) or DirectError (field-level problems)."""
    from disputes.intake import direct as dd
    from disputes.intake.clock import compute_clock
    if role not in EXTENSION_ROLES:
        raise DirectForbidden("Only a specialist or supervisor can record an extension.")
    reason = (reason or "").strip()
    try:
        corr_id = int(corr_id)
    except (TypeError, ValueError):
        raise DirectError("Choose the correspondence that carries the new information.", field="corr_id") from None
    if len(reason) < MIN_REASON:
        raise DirectError(f"Say what new relevant information it adds, in at least {MIN_REASON} characters.",
                          field="ext_reason")
    with conn.transaction():
        case = repo.get_case(conn, tenant_id=tenant_id, case_id=case_id, for_update=True)
        if expected_version is not None and case["version"] != expected_version:
            raise repo.StaleVersion(case_id)
        if case["channel"] != CHANNEL_DIRECT:
            raise DirectError("Only a direct dispute can be extended.", field="corr_id")
        if case["state"] in CLOSED_STATES:
            raise DirectError("The case is closed; a later letter opens a new linked case.", field="corr_id")
        corr = get_correspondence(conn, tenant_id=tenant_id, case_id=case_id, corr_id=corr_id)
        if corr is None:
            raise DirectError("Choose correspondence attached to this case.", field="corr_id")
        cur_due = _as_date(case.get("response_due_date"))
        if cur_due is None:
            raise DirectError("The case has no due date to extend.", field="corr_id")
        already = extension_for(conn, tenant_id=tenant_id, case_id=case_id) is not None
        new_due, why = dd.extension_check(original_due=cur_due, current_due=cur_due,
                                          correspondence_received=corr["date_received"], already_extended=already)
        if new_due is None:
            raise DirectError(why, field="corr_id")
        rule = dd.extension_detail(old_due=cur_due, new_due=new_due)
        clock = compute_clock(new_due, now, cfg)
        conn.execute("INSERT INTO due_date_extensions (tenant_id, case_id, corr_id, old_due_date, new_due_date, reason, "
                     "rule, recorded_by, recorded_role) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)",
                     (tenant_id, case_id, corr_id, cur_due, new_due, reason, _json(rule), actor_id, role.value))
        repo.update_case_fields(conn, tenant_id=tenant_id, case_id=case_id, response_due_date=new_due,
                                internal_target_date=clock.internal_target, clock_state=str(clock.state))
        append_event(conn, tenant_id=tenant_id, case_id=case_id, event_type="DUE_DATE_EXTENDED",
                     actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=role.value,
                     payload=to_jsonable({**rule, "corr_id": corr_id, "correspondence_received": corr["date_received"],
                                          "reason": reason, "old_internal_target": case.get("internal_target_date"),
                                          "new_internal_target": clock.internal_target,
                                          "clock_state": str(clock.state), "clock_table_versions": clock.table_versions}))
        return repo.get_case(conn, tenant_id=tenant_id, case_id=case_id)


__all__ = ["cross_channel_matches", "link", "links_for", "link_between", "find_follow_up_target",
           "attach_correspondence", "correspondence_for", "unread", "open_correspondence", "extension_for",
           "extension_eligible", "record_extension", "CLOSED_STATES", "ROUTE_WORDS", "DirectError", "DirectForbidden"]
