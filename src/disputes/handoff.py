"""R-42 client handoff (PRD v1.3 §6.1 Q14). A case attribute, not a state.

Open: any state except SUBMITTED_STUB and OUT_OF_SCOPE; one open at a time. Opening stores {reason, at,
by, CRA due date} and, if the case is not ESCALATED, moves it to ESCALATED with event reason
`CLIENT_HANDOFF:<reason>`. Cases routed ID_FRAUD_SUSPECTED open one automatically (system actor).
While open, APPROVE and package generation are refused ("client handoff open").
Close (SUPERVISOR, note of at least 10 characters) with CONTINUE (ESCALATED -> IN_REVIEW, the analyst
finishes normally) or OUT_OF_SCOPE (ESCALATED -> OUT_OF_SCOPE). Every step is an audit event.
"""
from __future__ import annotations

from disputes.audit.chain import append_event
from disputes.db import repo
from disputes.domain import ActorType, CaseState as S, Role
from disputes.investigation import log as inv
from disputes.workflow import state_machine

REASONS = ("ID_FRAUD_SUSPECTED", "CLIENT_RECORDS_NEEDED", "DELETE_PREAPPROVAL", "POLICY_DECISION",
           "LEGAL_OR_REGULATOR", "OTHER")
REASON_LABELS = {"ID_FRAUD_SUSPECTED": "Possible identity theft: your fraud team decides",
                 "CLIENT_RECORDS_NEEDED": "We need records from you", "DELETE_PREAPPROVAL": "Deletion needs your approval",
                 "POLICY_DECISION": "Needs a policy decision from you", "LEGAL_OR_REGULATOR": "Legal or regulator matter",
                 "OTHER": "Other"}
RESULTS = ("CONTINUE", "OUT_OF_SCOPE")
CLOSED_STATES = (S.SUBMITTED_STUB.value, S.OUT_OF_SCOPE.value, S.ATTACHED.value)
MIN_TEXT = 10


class HandoffError(ValueError):
    def __init__(self, msg: str, field: str | None = None):
        super().__init__(msg)
        self.field = field


class HandoffForbidden(PermissionError):
    pass


def open_for(conn, *, tenant_id: str, case_id: str) -> dict | None:
    r = conn.execute("SELECT * FROM client_handoffs WHERE tenant_id = %s AND case_id = %s AND closed_at IS NULL",
                     (tenant_id, case_id)).fetchone()
    return dict(r) if r else None


def history(conn, *, tenant_id: str, case_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM client_handoffs WHERE tenant_id = %s AND case_id = %s ORDER BY handoff_id",
        (tenant_id, case_id)).fetchall()]


def open_handoff(conn, *, tenant_id: str, case_id: str, reason: str, reason_text: str = "",
                 actor_type: ActorType = ActorType.SYSTEM, actor_id: str = "system:pipeline",
                 actor_role: Role | None = None) -> dict:
    if actor_type == ActorType.HUMAN and actor_role not in (Role.SUPERVISOR,):
        raise HandoffForbidden("only a supervisor can hand a case to the client")
    if reason not in REASONS:
        raise HandoffError("Choose a reason from the list.", field="reason")
    text = (reason_text or "").strip()
    if reason == "OTHER" and len(text) < MIN_TEXT:
        raise HandoffError(f"For Other, write at least {MIN_TEXT} characters (you wrote {len(text)}).",
                           field="reason_text")
    with conn.transaction():
        case = repo.get_case(conn, tenant_id=tenant_id, case_id=case_id, for_update=True)
        if case["state"] in CLOSED_STATES:
            raise HandoffError("A closed case can't be handed to the client.", field="reason")
        if open_for(conn, tenant_id=tenant_id, case_id=case_id):
            raise HandoffError("This case already has an open client handoff.", field="reason")
        if inv.is_fraud_case(case):                        # R-62 AC-62.5: the fraud checks come first
            missing = inv.identity_steps_missing(conn, tenant_id=tenant_id, case_id=case_id)
            if missing:
                raise HandoffError("Record these identity-fraud steps first: "
                                   + "; ".join(m["label"] for m in missing) + ".", field="reason")
        row = dict(conn.execute(
            "INSERT INTO client_handoffs (tenant_id, case_id, reason, reason_text, cra_due_date, opened_by, opened_role) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (tenant_id, case_id, reason, text or None, case.get("response_due_date"), actor_id,
             actor_role.value if actor_role else None)).fetchone())
        append_event(conn, tenant_id=tenant_id, case_id=case_id, event_type="CLIENT_HANDOFF_OPENED",
                     actor_type=actor_type, actor_id=actor_id, actor_role=actor_role.value if actor_role else None,
                     payload={"rule_id": "R-42", "handoff_id": row["handoff_id"], "reason": reason,
                              "reason_text": text or None,
                              "cra_due_date": str(row["cra_due_date"]) if row["cra_due_date"] else None})
        if case["state"] != S.ESCALATED.value:
            state_machine.transition(conn, tenant_id=tenant_id, case_id=case_id, to=S.ESCALATED,
                                     actor_type=actor_type, actor_id=actor_id, actor_role=actor_role,
                                     reason=f"CLIENT_HANDOFF:{reason}")
        return row


def close_handoff(conn, *, tenant_id: str, case_id: str, result: str, note: str, actor_id: str,
                  actor_role: Role) -> dict:
    if actor_role != Role.SUPERVISOR:
        raise HandoffForbidden("only a supervisor can close a client handoff")
    if result not in RESULTS:
        raise HandoffError("Choose what happens next.", field="result")
    note = (note or "").strip()
    if len(note) < MIN_TEXT:
        raise HandoffError(f"Write at least {MIN_TEXT} characters (you wrote {len(note)}).", field="handoff_note")
    with conn.transaction():
        repo.get_case(conn, tenant_id=tenant_id, case_id=case_id, for_update=True)
        h = open_for(conn, tenant_id=tenant_id, case_id=case_id)
        if not h:
            raise HandoffError("There is no open client handoff on this case.", field="result")
        row = dict(conn.execute(
            "UPDATE client_handoffs SET closed_at = now(), closed_by = %s, close_note = %s, close_result = %s "
            "WHERE handoff_id = %s RETURNING *", (actor_id, note, result, h["handoff_id"])).fetchone())
        append_event(conn, tenant_id=tenant_id, case_id=case_id, event_type="CLIENT_HANDOFF_CLOSED",
                     actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=actor_role.value,
                     payload={"rule_id": "R-42", "handoff_id": h["handoff_id"], "result": result, "note": note})
        case = repo.get_case(conn, tenant_id=tenant_id, case_id=case_id)
        if case["state"] != S.ESCALATED.value:
            state_machine.transition(conn, tenant_id=tenant_id, case_id=case_id, to=S.ESCALATED,
                                     actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=actor_role,
                                     reason="CLIENT_HANDOFF_CLOSED")
        to = S.IN_REVIEW if result == "CONTINUE" else S.OUT_OF_SCOPE
        state_machine.transition(conn, tenant_id=tenant_id, case_id=case_id, to=to, actor_type=ActorType.HUMAN,
                                 actor_id=actor_id, actor_role=actor_role, reason=f"CLIENT_HANDOFF_CLOSED:{result}")
        if result == "CONTINUE":
            repo.update_case_fields(conn, tenant_id=tenant_id, case_id=case_id, assigned_to=actor_id)
        return row
