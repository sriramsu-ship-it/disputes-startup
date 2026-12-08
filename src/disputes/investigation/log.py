"""R-54 investigation log: what was checked, in order, including what was not found. OWNER: investigation agent.

A step is {seq, step_type, source, action, result, evidence_ids, detail, actor, at}. The pipeline writes a
SYSTEM step for every source it consults; staff add MANUAL_CHECK steps. Each step is stored in the
insert-only `investigation_steps` table and written as an INVESTIGATION_STEP audit event in the same
transaction. The required-steps checklist (reference table `investigation_checklist`, R-35 format) gates
APPROVE (R-54 items 3-4 and 7)."""
from __future__ import annotations

from disputes import reference
from disputes.audit.chain import append_event
from disputes.domain import ActorType, to_jsonable

RESULTS = ("FOUND", "NOT_FOUND", "MATCH", "MISMATCH", "CONFLICT", "UNAVAILABLE", "NOT_APPLICABLE")
SYSTEM_STEP_TYPES = ("ACDV_FIELDS", "ATTACHMENT", "SOR_ACCOUNT", "LEDGER_WINDOW", "PAYMENT_PROFILE",
                     "NOTES_STRUCTURED", "NOTES_FREE_TEXT", "FURNISHING_RECORD", "PRIOR_DISPUTES", "CLAIM_EXTRACTION",
                     "CLAIM_MAPPING", "RULE_EVALUATION", "BLOCK_REGISTRY", "RED_FLAGS", "ACCOUNT_OPENING")
PLAIN_LABELS = {
    "ACDV_FIELDS": "Bureau request (ACDV)", "ATTACHMENT": "Attachment", "SOR_ACCOUNT": "Account record",
    "LEDGER_WINDOW": "Ledger for the disputed months", "PAYMENT_PROFILE": "Reported payment history",
    "NOTES_STRUCTURED": "Servicing notes (structured)", "NOTES_FREE_TEXT": "Servicing notes (free text)",
    "FURNISHING_RECORD": "Bureaus this account is reported to", "PRIOR_DISPUTES": "Earlier disputes on this account", "CLAIM_EXTRACTION": "Consumer's claims read from the letter",
    "CLAIM_MAPPING": "Claim matched to records", "RULE_EVALUATION": "Outcome rule", "MANUAL_CHECK": "Manual check",
    "BLOCK_REGISTRY": "Block registry", "RED_FLAGS": "Identity match (red flags)",
    "ACCOUNT_OPENING": "Account opening",
}  # UX note §2: plain words, one table
# R-61 balance (AC-61.5): LEDGER_WINDOW is shared with PAYMENT_HISTORY; BALANCE_RECON is new.
SYSTEM_STEP_TYPES += ("BALANCE_RECON",)
PLAIN_LABELS["BALANCE_RECON"] = "Balance reconciliation"
# R-60 account status (AC-60.5): three new step types; the shared steps are as for BALANCE.
SYSTEM_STEP_TYPES += ("STATUS_HISTORY", "REPORTED_STATUS", "DATES_CHECK")
PLAIN_LABELS.update({"STATUS_HISTORY": "Status history", "REPORTED_STATUS": "Status as furnished",
                     "DATES_CHECK": "Account dates (opened, closed, first delinquency, paid)"})
MANUAL = "MANUAL_CHECK"
MANUAL_SOURCES = ("CLIENT_SERVICING", "CLIENT_COLLECTIONS", "DOCUMENT_REQUEST", "OTHER")
MANUAL_MIN_CHARS = 10
TABLE = "investigation_checklist"
# A required step counts as recorded unless its only entries are UNAVAILABLE (R-54 item 4).
_NOT_RECORDED = {"UNAVAILABLE"}


class StepError(ValueError):
    pass


def _next_seq(conn, tenant_id: str, case_id: str) -> int:
    # Serialise writers per case: the case row lock is already held by review actions; the pipeline
    # writes steps in its own single-writer run.
    r = conn.execute("SELECT coalesce(max(seq), 0) + 1 AS n FROM investigation_steps WHERE tenant_id = %s "
                     "AND case_id = %s", (tenant_id, case_id)).fetchone()
    return int(r["n"])


def record(conn, *, tenant_id: str, case_id: str, step_type: str, source: str, action: str, result: str,
           evidence_ids=(), detail: str = "", covers_step_type: str | None = None,
           actor_type: str = ActorType.SYSTEM.value, actor_id: str = "system:pipeline",
           actor_role: str | None = None) -> dict:
    """Insert one step and its audit event (atomically; nests inside the caller's transaction)."""
    if result not in RESULTS:
        raise StepError(f"unknown result {result!r}")
    if covers_step_type is not None and step_type != MANUAL:
        raise StepError("covers_step_type is only for MANUAL_CHECK steps")
    with conn.transaction():   # own savepoint: never leaves an implicit transaction open on the caller
        seq = _next_seq(conn, tenant_id, case_id)
        row = conn.execute(
            "INSERT INTO investigation_steps (tenant_id, case_id, seq, step_type, source, action, result, evidence_ids, "
            "detail, covers_step_type, actor_type, actor_id, actor_role) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "RETURNING *",
            (tenant_id, case_id, seq, step_type, source, action, result, list(evidence_ids or ()), detail or "",
             covers_step_type, str(actor_type), actor_id, actor_role)).fetchone()
        step = as_dict(row)
        append_event(conn, tenant_id=tenant_id, case_id=case_id, event_type="INVESTIGATION_STEP",
                     actor_type=ActorType(str(actor_type)), actor_id=actor_id, actor_role=actor_role,
                     payload=to_jsonable({"rule_id": "R-54", **{k: v for k, v in step.items() if k != "at"}}))
        return step


def as_dict(row) -> dict:
    keys = ("seq", "step_type", "source", "action", "result", "evidence_ids", "detail", "covers_step_type",
            "actor_type", "actor_id", "actor_role", "at")
    return {k: (list(row[k]) if k == "evidence_ids" else row[k]) for k in keys}


def steps_for(conn, *, tenant_id: str, case_id: str) -> list[dict]:
    return [as_dict(r) for r in conn.execute(
        "SELECT * FROM investigation_steps WHERE tenant_id = %s AND case_id = %s ORDER BY seq",
        (tenant_id, case_id)).fetchall()]


# ---------------------------------------------------------------- checklist (R-54 items 3, 4, 7)
def checklist(categories, *, has_letter: bool, skip: str = "") -> list[dict]:
    """Required step entries for the case's categories, minus the config skip list (AC-54.5)."""
    skipped = {s.strip() for s in (skip or "").split(",") if s.strip()}
    cats = {str(c) for c in categories or ()}
    out, seen = [], set()
    for e in reference.load(TABLE)["entries"]:
        if e["category"] not in cats or e["step_type"] in skipped or e["step_type"] in seen:
            continue
        if e.get("required_if") == "has_letter_or_free_text" and not has_letter:
            continue
        seen.add(e["step_type"])
        out.append(e)
    return out


def nothing_found_is_normal() -> set[str]:
    """Step types whose NOT_FOUND is routine (UX review of PR #30): shown neutral, not as an exception."""
    return {e["step_type"] for e in reference.load(TABLE)["entries"] if e.get("nothing_found_is_normal")}


def recorded_types(steps: list[dict]) -> set[str]:
    """Step types that count as recorded: a system step of that type whose result is not UNAVAILABLE,
    or a MANUAL_CHECK covering that type (any result; R-54 item 7)."""
    have: set[str] = set()
    for s in steps:
        if s["step_type"] == MANUAL:
            if s.get("covers_step_type"):
                have.add(s["covers_step_type"])
        elif s["result"] not in _NOT_RECORDED:
            have.add(s["step_type"])
    return have


def missing_required(steps: list[dict], categories, *, has_letter: bool, skip: str = "") -> list[dict]:
    have = recorded_types(steps)
    return [e for e in checklist(categories, has_letter=has_letter, skip=skip) if e["step_type"] not in have]


def has_letter_or_free_text(dispute: dict) -> bool:
    return bool((dispute or {}).get("attachments")) or bool(str((dispute or {}).get("free_text") or "").strip())


# ---------------------------------------------------------------- R-62 handoff gate (AC-62.5)
FRAUD_CATEGORY = "IDENTITY_FRAUD"


def is_fraud_case(case: dict) -> bool:
    return ("ID_FRAUD_SUSPECTED" in (case.get("escalation_reasons") or [])
            or FRAUD_CATEGORY in (case.get("categories") or []))


def identity_steps_missing(conn, *, tenant_id: str, case_id: str) -> list[dict]:
    """IDENTITY_FRAUD required steps not yet recorded (system or manual). The handoff waits for all of them."""
    steps = steps_for(conn, tenant_id=tenant_id, case_id=case_id)
    return missing_required(steps, [FRAUD_CATEGORY], has_letter=False)
