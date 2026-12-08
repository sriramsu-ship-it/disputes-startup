"""R-62 identity-theft block registry (roadmap-2026-12.md §4b; design notes batch2 R-62). SYNTHETIC ONLY.

A block is {account, CRA(s), whole tradeline or listed fields, source, reference, received date, recorded by,
status}. Only a SUPERVISOR records or releases one (AC-62.3); a release needs a reason of at least 10 characters
and a client-confirmation reference (AC-62.4) and is never automatic. Without a case, the source must be a bureau
notice or a consumer report, and the reference and received date are required (PM ruling 2026-12-06).
Effects live elsewhere: the pipeline logs a BLOCK_REGISTRY step and escalates BLOCKED_ACCOUNT (no VERIFY, no
draft); the next-cycle check raises blocked-data alerts (cycle.py). This module computes no statutory deadline
(AC-62.6, ADR-010): when and how long blocks apply is for counsel.
"""
from __future__ import annotations

import re
from datetime import date

from disputes import reference
from disputes.audit.chain import append_event
from disputes.domain import ActorType, Role

SOURCES = ("CRA_605B_NOTICE", "CONSUMER_ID_THEFT_REPORT", "CLIENT_DECISION")
SOURCE_LABELS = {"CRA_605B_NOTICE": "Bureau block notice (605B)",
                 "CONSUMER_ID_THEFT_REPORT": "Consumer identity theft report",
                 "CLIENT_DECISION": "Client decision"}
NO_CASE_SOURCES = ("CRA_605B_NOTICE", "CONSUMER_ID_THEFT_REPORT")
FIELDS = ("ACCOUNT_STATUS", "BALANCE", "PAYMENT_HISTORY", "DATES")
FIELD_LABELS = {"ACCOUNT_STATUS": "status", "BALANCE": "balance", "PAYMENT_HISTORY": "payment history",
                "DATES": "dates"}
MIN_REASON = 10
COUNSEL_LINE = ("When and how long blocks apply is for counsel to confirm. This tool records blocks; "
                "it does not compute deadlines.")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class BlockError(ValueError):
    def __init__(self, msg: str, field: str | None = None):
        super().__init__(msg)
        self.field = field


class BlockForbidden(PermissionError):
    pass


def known_cras() -> tuple[str, ...]:
    return tuple(e["label"] for e in reference.load("cra_labels")["entries"])


def _require_supervisor(role, what: str) -> None:
    if role != Role.SUPERVISOR:
        raise BlockForbidden(f"only a supervisor can {what} an identity-theft block")


def record(conn, *, tenant_id: str, account_number: str, cras, scope: str, fields=(), ph_from: str | None = None,
           source: str, reference_text: str, received: date | None, note: str = "", case_id: str | None = None,
           actor_id: str, actor_role, today: date) -> dict:
    _require_supervisor(actor_role, "record")
    account_number = (account_number or "").strip()
    if not account_number:
        raise BlockError("Choose the account.", field="account")
    cras = sorted({c for c in cras or () if c})
    if not cras or any(c not in known_cras() for c in cras):
        raise BlockError("Choose at least one bureau.", field="cras")
    if scope not in ("TRADELINE", "FIELDS"):
        raise BlockError("Choose what is blocked.", field="scope")
    fields = sorted({f for f in fields or () if f}) if scope == "FIELDS" else []
    if scope == "FIELDS" and (not fields or any(f not in FIELDS for f in fields)):
        raise BlockError("Choose at least one field to block.", field="fields")
    ph_from = (ph_from or "").strip() or None
    if scope != "FIELDS" or "PAYMENT_HISTORY" not in fields:
        ph_from = None
    elif ph_from and not _MONTH.match(ph_from):
        raise BlockError("Write the first blocked month as YYYY-MM.", field="ph_from")
    if source not in SOURCES:
        raise BlockError("Choose the source.", field="source")
    if case_id is None and source not in NO_CASE_SOURCES:
        raise BlockError("Recording without a case: the source must be a bureau block notice or a consumer "
                         "identity theft report.", field="source")
    reference_text = (reference_text or "").strip()
    if not reference_text:
        raise BlockError("Write the reference for the client's confirmation (ticket or email ID)."
                         if case_id else "Recording without a case: a notice reference is required.",
                         field="reference")
    if received is None:
        raise BlockError("Enter the date the notice or report was received.", field="received")
    if received > today:
        raise BlockError("The received date can't be after today.", field="received")
    with conn.transaction():
        if case_id is not None:
            c = conn.execute("SELECT account_number FROM cases WHERE tenant_id = %s AND case_id = %s",
                             (tenant_id, case_id)).fetchone()
            if c is None or c["account_number"] != account_number:
                raise BlockError("The account does not belong to this case.", field="account")
        row = dict(conn.execute(
            "INSERT INTO account_blocks (tenant_id, account_number, cras, scope, fields, ph_from, source, reference, "
            "received_date, note, case_id, recorded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (tenant_id, account_number, cras, scope, fields, ph_from, source, reference_text, received,
             (note or "").strip() or None, case_id, actor_id)).fetchone())
        append_event(conn, tenant_id=tenant_id, case_id=case_id, event_type="BLOCK_RECORDED",
                     actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=Role.SUPERVISOR.value,
                     payload={"rule_id": "R-62", "block_id": row["block_id"], "old": None, "new": _state(row)})
        row["escalated_cases"] = escalate_open_cases(conn, tenant_id=tenant_id, account_number=account_number,
                                                     block_id=row["block_id"], actor_id=actor_id)
        return row


REEVALUATED_STATES = ("DRAFT_READY", "IN_REVIEW", "AWAITING_SECOND_APPROVAL", "APPROVED", "ESCALATED")


def escalate_open_cases(conn, *, tenant_id: str, account_number: str, block_id: int, actor_id: str) -> list[str]:
    """R-62 item 2c for cases already open on the account (UX review of #45): each gets BLOCKED_ACCOUNT, a new
    DECISION version proposing escalation (rule R-62.BLOCKED_ACCOUNT), and moves to ESCALATED. Cases still in
    the pipeline pick the block up at their own BLOCK_REGISTRY step. Call inside the caller's transaction."""
    from disputes.db import repo
    from disputes.domain import ArtifactKind, CaseState
    from disputes.rules.outcome import RULES_VERSION
    from disputes.workflow import state_machine
    done = []
    rows = conn.execute("SELECT case_id FROM cases WHERE tenant_id = %s AND account_number = %s AND state = ANY(%s) "
                        "ORDER BY case_id", (tenant_id, account_number, list(REEVALUATED_STATES))).fetchall()
    for r in rows:
        cid = r["case_id"]
        case = repo.get_case(conn, tenant_id=tenant_id, case_id=cid, for_update=True)
        reasons = list(case.get("escalation_reasons") or [])
        if "BLOCKED_ACCOUNT" not in reasons:
            reasons.append("BLOCKED_ACCOUNT")
        old = repo.latest_artifact(conn, tenant_id=tenant_id, case_id=cid, kind=ArtifactKind.DECISION)
        d = dict((old or {}).get("data") or {})
        firing = {"rule_id": "R-62.BLOCKED_ACCOUNT", "rules_version": RULES_VERSION, "result": "BLOCKED_ACCOUNT",
                  "evidence_ids": [], "detail": f"identity-theft block {block_id} recorded while the case was open; "
                                                f"was {d.get('outcome') or case.get('proposed_outcome')}"}
        d.update({"outcome": "ESCALATED", "corrections": [],
                  "escalation_reasons": sorted(set(d.get("escalation_reasons") or []) | {"BLOCKED_ACCOUNT"}),
                  "firings": list(d.get("firings") or []) + [firing]})
        repo.put_artifact(conn, tenant_id=tenant_id, case_id=cid, kind=ArtifactKind.DECISION, data=d,
                          created_by="system:block-registry")
        repo.update_case_fields(conn, tenant_id=tenant_id, case_id=cid, escalation_reasons=reasons,
                                proposed_outcome="ESCALATED")
        append_event(conn, tenant_id=tenant_id, case_id=cid, event_type="BLOCK_APPLIED_TO_CASE",
                     actor_type=ActorType.SYSTEM, actor_id="system:block-registry", actor_role=None,
                     payload={"rule_id": "R-62", "block_id": block_id, "recorded_by": actor_id,
                              "previous_proposal": firing["detail"].rsplit("was ", 1)[-1]})
        if case["state"] != CaseState.ESCALATED.value:
            state_machine.transition(conn, tenant_id=tenant_id, case_id=cid, to=CaseState.ESCALATED,
                                     actor_type=ActorType.SYSTEM, actor_id="system:block-registry",
                                     reason="BLOCKED_ACCOUNT", detail={"block_id": block_id})
        done.append(cid)
    return done


def release(conn, *, tenant_id: str, block_id: int, reason: str, reference_text: str, actor_id: str,
            actor_role) -> dict:
    _require_supervisor(actor_role, "release")
    reason = (reason or "").strip()
    reference_text = (reference_text or "").strip()
    if len(reason) < MIN_REASON:
        raise BlockError(f"Write a reason of at least {MIN_REASON} characters (you wrote {len(reason)}).",
                         field="release_reason")
    if not reference_text:
        raise BlockError("Write the reference for the client's confirmation.", field="release_reference")
    with conn.transaction():
        old = conn.execute("SELECT * FROM account_blocks WHERE tenant_id = %s AND block_id = %s FOR UPDATE",
                           (tenant_id, block_id)).fetchone()
        if old is None or old["status"] != "ACTIVE":
            raise BlockError("This block is already released or does not exist.", field="release_reason")
        row = dict(conn.execute(
            "UPDATE account_blocks SET status = 'RELEASED', released_by = %s, released_at = now(), "
            "release_reason = %s, release_reference = %s WHERE block_id = %s RETURNING *",
            (actor_id, reason, reference_text, block_id)).fetchone())
        closed = conn.execute("UPDATE reporting_alerts SET closed_at = now() WHERE block_id = %s AND closed_at IS NULL "
                              "RETURNING alert_id", (block_id,)).fetchall()
        append_event(conn, tenant_id=tenant_id, case_id=old["case_id"], event_type="BLOCK_RELEASED",
                     actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=Role.SUPERVISOR.value,
                     payload={"rule_id": "R-62", "block_id": block_id, "old": _state(old), "new": _state(row),
                              "alerts_closed": [a["alert_id"] for a in closed]})
        return row


def _state(r) -> dict:
    return {"status": r["status"], "account_number": r["account_number"], "cras": list(r["cras"]),
            "scope": r["scope"], "fields": list(r["fields"]), "ph_from": r["ph_from"], "source": r["source"],
            "reference": r["reference"], "received_date": str(r["received_date"]),
            "release_reason": r["release_reason"], "release_reference": r["release_reference"]}


# ---------------------------------------------------------------- queries
def active_for(conn, *, tenant_id: str, account_number: str | None) -> list[dict]:
    if not account_number:
        return []
    return [dict(r) for r in conn.execute(
        "SELECT * FROM account_blocks WHERE tenant_id = %s AND account_number = %s AND status = 'ACTIVE' "
        "ORDER BY block_id", (tenant_id, account_number)).fetchall()]


def active_accounts(conn, *, tenant_id: str) -> set[str]:
    return {r["account_number"] for r in conn.execute(
        "SELECT DISTINCT account_number FROM account_blocks WHERE tenant_id = %s AND status = 'ACTIVE'",
        (tenant_id,)).fetchall()}


def listing(conn, *, tenant_id: str, status: str = "ACTIVE", released_since=None) -> list[dict]:
    q = ("SELECT b.*, (SELECT count(*) FROM cases c WHERE c.tenant_id = b.tenant_id "
         "AND c.account_number = b.account_number) AS related_cases FROM account_blocks b "
         "WHERE b.tenant_id = %s AND b.status = %s")
    args: list = [tenant_id, status]
    if released_since is not None:
        q += " AND b.released_at >= %s"
        args.append(released_since)
    q += " ORDER BY " + ("b.recorded_at DESC" if status == "ACTIVE" else "b.released_at DESC") + ", b.block_id"
    return [dict(r) for r in conn.execute(q, args).fetchall()]


def get(conn, *, tenant_id: str, block_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM account_blocks WHERE tenant_id = %s AND block_id = %s",
                     (tenant_id, block_id)).fetchone()
    return dict(r) if r else None


def scope_words(b: dict) -> str:
    """'whole tradeline' or 'Blocked fields: balance, payment history from Mar 2026'."""
    if b["scope"] == "TRADELINE":
        return "whole tradeline"
    parts = []
    for f in b["fields"]:
        w = FIELD_LABELS.get(f, f)
        if f == "PAYMENT_HISTORY" and b.get("ph_from"):
            from disputes.agents.text import month_label
            w += " from " + month_label(b["ph_from"])
        parts.append(w)
    return "blocked fields: " + ", ".join(parts)


def blocked_in_row(b: dict, row: dict | None) -> str | None:
    """What blocked data a next-cycle file row carries, in words, or None. The placeholder file schema carries
    only payment history, so a block of status, balance or dates alone cannot be checked from it."""
    if row is None:
        return None
    if b["scope"] == "TRADELINE":
        return "whole tradeline"
    if "PAYMENT_HISTORY" in b["fields"]:
        months = sorted(m for m in (row.get("payment_history") or {}) if not b.get("ph_from") or m >= b["ph_from"])
        if months:
            return "payment history " + (months[0] if len(months) == 1 else f"{months[0]} to {months[-1]}")
    return None
