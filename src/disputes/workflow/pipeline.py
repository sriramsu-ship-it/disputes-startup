"""Case pipeline orchestrator. OWNER: platform-core agent.

Runs one dispute from intake to DRAFT_READY / ESCALATED / OUT_OF_SCOPE, persisting every
artifact (db.repo.put_artifact) and audit event (audit.chain.append_event), with state changes
via workflow.state_machine.transition. Each step commits atomically with its audit event
(ADR-002). Fail safe: any unexpected exception escalates the case, never drops it.

Steps (PRD §6):
 1 intake: map + validate (R-02), duplicate check (R-04: duplicate -> no case, log
   DUPLICATE_IGNORED), create case RECEIVED, attachments + limits (R-03/R-33), clock (R-05),
   suspicious content (R-14), repeat link (R-04)
 2 classify + route (R-06/R-07) -> CLASSIFIED -> INVESTIGATING | OUT_OF_SCOPE | ESCALATED
 3 claims (R-11) -> disputed months (R-08) -> evidence (R-08) -> comparison (R-09)
 4 claim mapping (R-11) -> decision (R-10)
 5 draft + validator (R-12/R-13) for VERIFY/MODIFY (and for escalated cases where a draft helps
   the reviewer, except ID fraud and OUT_OF_SCOPE: no draft)
 6 -> DRAFT_READY or ESCALATED (all reasons recorded on the case)
LLM_UNAVAILABLE at any step: escalate, keep deterministic results visible (R-15).

The pipeline depends on the other modules only through `Deps`, so it can be tested with fakes
while those modules are built in parallel.

Implementation notes (platform-core):
- Transactions: every DB step runs in `with conn.transaction()`. If the caller already has a
  transaction open, the steps become savepoints and the caller commits.
- INTAKE_INVALID stops at intake (no LLM call, R-02). DOC_UNREADABLE and BREACHED are recorded
  and carried as upstream escalations; classification and investigation still run so the
  reviewer sees deterministic results, and the case ends ESCALATED.
- Repeat link (R-04) needs the category set, so it runs right after classification
  (repeat key = account + category). Cases stopped at intake are not repeat-linked.
- ESCALATE_FRAUD / MULTI_ISSUE / CLASS_CONFLICT and OUT_OF_SCOPE stop after classification
  (no investigation, no draft). ID fraud sets priority=100.
- Investigated cases are always drafted (unless the LLM is down) so the reviewer has a draft,
  including escalated ones. A DRAFT_INVALID re-runs `decide` with DRAFT_INVALID upstream so the
  stored Decision matches the final escalation set (DECISION artifact v2).
- LlmUnavailable at any LLM step: later LLM steps are skipped, deterministic steps still run
  (evidence, comparison, decision), the case ends ESCALATED / LLM_UNAVAILABLE.
- Any other exception: the failed step's writes roll back, a PIPELINE_ERROR event records the
  error, and the case moves to ESCALATED (STATE_CHANGED reason "SYSTEM_ERROR"; the closed
  EscalationReason list has no system-error value, see the contract-change request in
  docs/engineering/stage-notes/platform-core.md).
"""
from __future__ import annotations

import logging
import traceback
from dataclasses import dataclass, field, is_dataclass, replace
from datetime import date, datetime, timezone
from typing import Any, Callable

import psycopg

from disputes.audit.chain import append_event, sha256_hex
from disputes.config import Config
from disputes.db import repo
from disputes.domain import (
    ActorType, ArtifactKind, CaseState as S, ClockState, EscalationReason as E, IntakeResult, Outcome, Route,
    to_jsonable,
)
from disputes.workflow import state_machine
from disputes_core.contracts import CHANNEL_ACDV, CHANNEL_DIRECT, INTAKE_ROUTES

log = logging.getLogger(__name__)

SYSTEM = "system:pipeline"
FRAUD_PRIORITY = 100
PIPELINE_VERSION = "1.0.0"


@dataclass
class Deps:
    """Injected module functions (defaults wire the real modules; tests pass fakes)."""
    validate_dispute: Callable
    inspect_attachments: Callable
    compute_clock: Callable
    detect_suspicious: Callable
    find_repeat: Callable
    classify: Callable
    extract_claims: Callable
    disputed_months: Callable
    gather_evidence: Callable
    compare_months: Callable
    map_claims: Callable
    decide: Callable
    draft_narrative: Callable
    make_budget: Callable          # (cfg) -> CaseBudget
    sor: Any                       # SystemOfRecord for this tenant
    # Batch 2 (R-60 / R-61): None = the real rules.status.check_status / rules.balance.check_balance.
    check_status: Callable | None = None
    check_balance: Callable | None = None
    # G-b1: months named only in the letter (None = the real rules.evidence.letter_months).
    letter_months: Callable | None = None


def default_deps(sor, llm_client, cfg: Config) -> Deps:
    """Wire the real module functions (imported lazily: they are built in parallel)."""
    from disputes.agents import claims as agent_claims
    from disputes.agents import classify as agent_classify
    from disputes.agents import draft as agent_draft
    from disputes.agents import llm as agent_llm
    from disputes.intake import attachments, clock, dedup, suspicious, validate
    from disputes.rules import compare, evidence, outcome

    return Deps(
        validate_dispute=validate.validate_dispute,
        inspect_attachments=attachments.inspect_attachments,
        compute_clock=clock.compute_clock,
        detect_suspicious=suspicious.detect,
        find_repeat=dedup.find_repeat,
        classify=agent_classify.classify,
        extract_claims=agent_claims.extract_claims,
        disputed_months=evidence.disputed_months,
        gather_evidence=evidence.gather_evidence,
        compare_months=compare.compare_months,
        map_claims=agent_claims.map_claims,
        decide=outcome.decide,
        draft_narrative=agent_draft.draft_narrative,
        make_budget=lambda c: agent_llm.CaseBudget(llm_client, c),
        sor=sor,
    )


@dataclass(frozen=True)
class PipelineResult:
    case_id: str | None            # None when the intake was a duplicate
    state: str
    duplicate_of: str | None = None


class NonSyntheticRefused(ValueError):
    """ADR-009 §1: a payload with synthetic != true is refused in synthetic mode (no case, no storage)."""


class _LlmDown(Exception):
    pass


# --------------------------------------------------------------------------- helpers
def _llm_unavailable_type():
    try:
        from disputes.agents.llm import LlmUnavailable
        return LlmUnavailable
    except Exception:  # pragma: no cover - the agents module always defines it
        return _LlmDown


def _parse_date(s) -> date | None:
    if isinstance(s, date) and not isinstance(s, datetime):
        return s
    if not isinstance(s, str):
        return None
    try:
        return date.fromisoformat(s.strip())
    except ValueError:
        return None


def _strip(s) -> str | None:
    return s.strip() if isinstance(s, str) and s.strip() else None


@dataclass
class _Run:
    conn: Any
    tenant_id: str
    dispute: Any
    deps: Deps
    cfg: Config
    now: datetime
    case_id: str | None = None
    reasons: list = field(default_factory=list)          # ordered, de-duplicated EscalationReason
    reason_sources: dict = field(default_factory=dict)   # reason -> step that raised it
    budget: Any = None
    logged_records: int = 0
    llm_down: bool = False
    step: str = "init"
    classification: Any = None
    decision: Any = None
    comparisons: list = field(default_factory=list)
    decided_with: tuple = ()
    months: list = field(default_factory=list)           # disputed months (R-08)
    months_defaulted: bool = False                       # PM ruling 2026-12-08 (1): BALANCE-only default cycle
    category_checks: tuple = ()                          # R-60 / R-61 CategoryCheck, computed once

    # -- persistence primitives (call inside a transaction)
    def event(self, event_type: str, payload: dict, *, actor_type=ActorType.SYSTEM, actor_id=SYSTEM,
              case_id: str | None | object = ...):
        cid = self.case_id if case_id is ... else case_id
        return append_event(self.conn, tenant_id=self.tenant_id, case_id=cid, event_type=event_type,
                            actor_type=actor_type, actor_id=actor_id, actor_role=None,
                            payload=to_jsonable(payload))

    def artifact(self, kind: ArtifactKind, data, created_by: str = SYSTEM) -> dict:
        row = repo.put_artifact(self.conn, tenant_id=self.tenant_id, case_id=self.case_id, kind=kind,
                                data=data, created_by=created_by)
        return {"kind": str(kind), "version": row["version"], "sha256": row["data_sha256"]}

    def fields(self, **kw):
        return repo.update_case_fields(self.conn, tenant_id=self.tenant_id, case_id=self.case_id, **kw)

    def log_step(self, step_type: str, source: str, action: str, result: str, evidence_ids=(), detail: str = ""):
        """R-54: one investigation-log step (and its audit event). Call inside a transaction."""
        from disputes.investigation import log as inv
        return inv.record(self.conn, tenant_id=self.tenant_id, case_id=self.case_id, step_type=step_type,
                          source=source, action=action, result=result, evidence_ids=tuple(evidence_ids),
                          detail=detail, actor_id=SYSTEM)

    def move(self, to: S, reason: str | None = None, detail: dict | None = None):
        return state_machine.transition(self.conn, tenant_id=self.tenant_id, case_id=self.case_id, to=to,
                                        actor_type=ActorType.SYSTEM, actor_id=SYSTEM, reason=reason,
                                        detail=to_jsonable(detail or {}))

    def state(self) -> str:
        return repo.get_case(self.conn, tenant_id=self.tenant_id, case_id=self.case_id)["state"]

    def add_reasons(self, reasons, source: str):
        for r in reasons or ():
            r = E(r)
            if r not in self.reasons:
                self.reasons.append(r)
                self.reason_sources[r.value] = source

    def flush_model_calls(self, step: str):
        """One MODEL_CALL event per new LlmCallRecord (R-15, R-21, R-30, R-36). In a transaction."""
        if self.budget is None:
            return
        try:
            records = list(self.budget.records)
        except Exception:  # a budget that cannot report its calls must not hide the step result
            records = []
        for rec in records[self.logged_records:]:
            self.event("MODEL_CALL", {"step": step, **to_jsonable(rec)}, actor_type=ActorType.MODEL,
                       actor_id=f"model:{getattr(rec, 'model_id', 'unknown')}")
        self.logged_records = len(records)

    def llm(self, step: str, fn: Callable, *args):
        """Run an LLM-backed step. LlmUnavailable -> mark LLM down, log the calls, return None."""
        if self.llm_down:
            return None
        try:
            return fn(*args)
        except _llm_unavailable_type() as e:
            self.llm_down = True
            with self.conn.transaction():
                self.flush_model_calls(step)
                self.add_reasons([E.LLM_UNAVAILABLE], step)
                self.event("LLM_UNAVAILABLE", {"step": step, "error": str(e)[:2000],
                                               "error_type": type(e).__name__})
            return None


# --------------------------------------------------------------------------- entry point
def process_dispute(conn, *, tenant_id: str, dispute, deps: Deps, cfg: Config, now: datetime) -> PipelineResult:
    """Run one canonical Dispute through the pipeline. Returns the case ID and final state.

    Raises only for: a tenant mismatch or non-synthetic payload in synthetic mode (before any
    write), or a database failure while recording a fail-safe escalation (the job layer retries).
    """
    if getattr(dispute, "tenant_id", tenant_id) != tenant_id:
        raise ValueError(f"dispute tenant {dispute.tenant_id!r} does not match {tenant_id!r}")
    if cfg.mode == "synthetic" and getattr(dispute, "synthetic", False) is not True:
        raise NonSyntheticRefused("synthetic mode refuses a payload not marked synthetic=true (ADR-009)")
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    run = _Run(conn=conn, tenant_id=tenant_id, dispute=dispute, deps=deps, cfg=cfg, now=now)
    dup = _create_case_or_duplicate(run)
    if dup is not None:
        return dup
    try:
        _run_steps(run)
    except Exception as e:  # fail safe (R-15, ADR-002): never drop a case
        log.error("pipeline error case=%s step=%s type=%s", run.case_id, run.step, type(e).__name__)
        _escalate_on_error(run, e)
    with conn.transaction():
        return PipelineResult(case_id=run.case_id, state=run.state())


# --------------------------------------------------------------------------- step 1a: case or duplicate
def _create_case_or_duplicate(run: _Run) -> PipelineResult | None:
    d, conn, tenant_id = run.dispute, run.conn, run.tenant_id
    control = _strip(d.control_number)
    for _attempt in range(2):
        try:
            with conn.transaction():
                if control:
                    orig = repo.find_case_by_control_number(conn, tenant_id=tenant_id, control_number=control)
                    if orig is not None:
                        repo.record_duplicate(conn, tenant_id=tenant_id, control_number=control,
                                              original_case_id=orig["case_id"],
                                              raw_payload_sha256=d.raw_payload_sha256)
                        run.event("DUPLICATE_IGNORED", {
                            "control_number": control, "original_case_id": orig["case_id"],
                            "raw_payload_sha256": d.raw_payload_sha256, "rule_id": "R-04.DUPLICATE"},
                            case_id=None)
                        return PipelineResult(case_id=None, state="DUPLICATE_IGNORED",
                                              duplicate_of=orig["case_id"])
                if getattr(d, "channel", None) == CHANNEL_DIRECT and getattr(d, "follow_up_to", None):
                    res = _follow_up(run, control)
                    if res is not None:
                        return res
                else:
                    _insert_case(run, control)
                return None
        except psycopg.errors.UniqueViolation:
            run.case_id = None      # a concurrent intake took the control number: retry as a duplicate
            continue
    raise RuntimeError("could not create case or record duplicate")


def _follow_up(run: _Run, control: str | None) -> PipelineResult | None:
    """PM rulings 2026-12-08 (2) and 2026-12-11 (3): a DIRECT letter quoting our reference of an earlier DIRECT case
    on the same account always opens its own case (a new dispute is never swallowed). Earlier case open -> linked
    PROPOSED_ATTACH; a SPECIALIST or SUPERVISOR confirms it (`direct_cases.confirm_attach`). Earlier case closed ->
    linked FOLLOW_UP_AFTER_CLOSE. A quoted reference that does not qualify opens an ordinary case. Every outcome is
    recorded on CASE_CREATED.follow_up. Runs inside the caller's transaction; always returns None."""
    from disputes import direct_cases as dc
    d = run.dispute
    target, why = dc.find_follow_up_target(run.conn, tenant_id=run.tenant_id, dispute=d)
    is_open = target is not None and target["state"] not in dc.CLOSED_STATES
    follow = {"quoted_reference": d.follow_up_to, "earlier_case_id": target["case_id"] if target else None,
              "matched": target is not None, "why_not": why,
              **({"proposed": "ATTACH" if is_open else "FOLLOW_UP_AFTER_CLOSE"} if target is not None else {})}
    _insert_case(run, control, follow_up=follow)
    if target is not None:
        dc.link(run.conn, tenant_id=run.tenant_id, case_id=run.case_id, linked_case_id=target["case_id"],
                kind="PROPOSED_ATTACH" if is_open else "FOLLOW_UP_AFTER_CLOSE", rule_id=dc.FOLLOW_RULE_ID,
                basis={"quoted_reference": d.follow_up_to, "earlier_state": target["state"],
                       "account_last4": (target.get("account_number") or "")[-4:]})
    return None


def _insert_case(run: _Run, control: str | None, follow_up: dict | None = None) -> None:
    d, conn = run.dispute, run.conn
    day = run.now.astimezone(timezone.utc).date()
    run.case_id = repo.next_case_id(conn, tenant_id=run.tenant_id, day=day)
    acct = _strip(d.account_number)
    repo.insert_case(conn, tenant_id=run.tenant_id, case={
        "case_id": run.case_id, "channel": d.channel or "ACDV", "control_number": control, "cra": _strip(d.cra),
        "account_number": acct, "account_last4": acct[-4:] if acct else None,
        "date_received": _parse_date(d.date_received), "response_due_date": _parse_date(d.response_due_date),
        "state": S.RECEIVED.value, "raw_payload_sha256": d.raw_payload_sha256, "synthetic": bool(d.synthetic),
        "intake_route": route if (route := getattr(d, "intake_route", None)) in INTAKE_ROUTES else None})
    art = run.artifact(ArtifactKind.DISPUTE, replace(d, identity_digest=()) if getattr(d, "identity_digest", ()) else d)
    # R-62: the identity digests are used once for the red-flag step and never stored (ADR-009).
    seen: set[str] = set()
    stored = []
    for a in d.attachments or ():
        att_id = str(a.attachment_id)
        while att_id in seen:            # malformed input with repeated IDs: keep every file
            att_id += "#dup"
        seen.add(att_id)
        page_count = a.page_count if isinstance(a.page_count, int) and not isinstance(a.page_count, bool) else 0
        repo.insert_attachment(conn, tenant_id=run.tenant_id, case_id=run.case_id, att={
            "attachment_id": att_id, "file_name": str(a.file_name or ""), "media_type": str(a.media_type or ""),
            "page_count": page_count, "sha256": str(a.sha256 or ""),
            "extracted_text": str(a.extracted_text or "").replace("\x00", ""), "metadata": a.metadata or {}})
        stored.append({"attachment_id": att_id, "sha256": a.sha256})
    run.event("CASE_CREATED", {
        "channel": d.channel, "control_number": control, "raw_payload_sha256": d.raw_payload_sha256,
        "source_schema_version": d.source_schema_version, "synthetic": d.synthetic, "artifact": art,
        "attachments": stored, "pipeline_version": PIPELINE_VERSION,
        **({"intake_route": getattr(d, "intake_route", None)} if d.channel == CHANNEL_DIRECT else {}),
        **({"follow_up": follow_up} if follow_up else {})})


# --------------------------------------------------------------------------- steps 1b-6
def _run_steps(run: _Run) -> None:
    d, deps, cfg = run.dispute, run.deps, run.cfg

    # ---- 1b intake checks (pure, no LLM)
    run.step = "intake"
    v_esc, v_errors = deps.validate_dispute(d)
    v_esc, v_errors = list(v_esc or ()), list(v_errors or ())
    due = _parse_date(d.response_due_date)
    received = _parse_date(d.date_received)
    due_rule = None
    if d.channel == CHANNEL_DIRECT:         # R-63 / AC-63.1: due date from the versioned deadline table only
        due = None
        if received is not None:
            from disputes.intake import direct as dd
            try:
                due, due_rule = dd.due_date(received)
            except Exception as exc:        # malformed or missing table: escalate, never guess a due date
                v_esc.append(E.INTAKE_INVALID)
                v_errors.append(f"direct due date: deadline table unusable ({type(exc).__name__})")
    if E.INTAKE_INVALID not in v_esc and (due is None or received is None):
        v_esc.append(E.INTAKE_INVALID)      # defence in depth: the clock needs both dates
        v_errors.append("pipeline: date_received/response_due_date missing or not ISO 8601")
    findings, too_many = deps.inspect_attachments(tuple(d.attachments or ()), cfg)
    findings = tuple(findings)
    clock = deps.compute_clock(due, run.now, cfg) if due is not None else None
    intake_esc = list(v_esc)
    if too_many or any(not f.readable for f in findings):
        intake_esc.append(E.DOC_UNREADABLE)
    if clock is not None and clock.state == ClockState.BREACHED:
        intake_esc.append(E.BREACHED)
    suspicion = deps.detect_suspicious(d, findings)
    run.attachment_findings = findings
    intake = IntakeResult(valid=E.INTAKE_INVALID not in intake_esc, escalations=tuple(dict.fromkeys(intake_esc)),
                          clock=clock, attachment_findings=findings, errors=tuple(v_errors), due_date_rule=due_rule)
    run.add_reasons(intake.escalations, "intake")
    with run.conn.transaction():
        a_int = run.artifact(ArtifactKind.INTAKE, intake)
        a_sus = run.artifact(ArtifactKind.SUSPICION, suspicion)
        upd = {"suspicion_level": str(suspicion.level), "escalation_reasons": [r.value for r in run.reasons]}
        if clock is not None:
            upd.update(clock_state=str(clock.state), internal_target_date=clock.internal_target,
                       response_due_date=clock.due_date)
        run.fields(**upd)
        run.event("INTAKE_VALIDATED", {
            "rule_ids": ["R-02", "R-03", "R-05", "R-33"] + (["R-63.DUE_DATE"] if due_rule else []), "valid": intake.valid,
            **({"due_date_rule": due_rule} if due_rule else {}),
            "escalations": intake.escalations, "errors": intake.errors, "too_many_attachments": too_many,
            "attachment_findings": findings, "clock": clock, "artifact": a_int})
        run.event("SUSPICION_CHECKED", {"rule_id": "R-14", "level": suspicion.level,
                                        "patterns_version": suspicion.patterns_version,
                                        "matches": len(suspicion.matches), "artifact": a_sus})
        _intake_steps(run, intake, findings, too_many)
    if not intake.valid:                    # R-02: escalate, no LLM call
        _finish(run)
        return

    # ---- 2 classify + route
    run.step = "classify"
    run.budget = deps.make_budget(cfg)
    classification = run.llm("classify", deps.classify, d, run.budget)
    if classification is None:              # LLM down: keep deterministic investigation visible
        _deterministic_only(run, claims=[])
        _finish(run)
        return
    if is_dataclass(classification) and hasattr(classification, "llm_suspicious"):   # R-14 flag on the record
        classification = replace(classification, llm_suspicious=bool(getattr(run.budget, "suspicious_flag", False)))
    classification, rerouted_from = _route_v2(classification)
    run.classification = classification
    with run.conn.transaction():
        run.flush_model_calls("classify")
        a_cls = run.artifact(ArtifactKind.CLASSIFICATION, classification)
        run.fields(categories=sorted(str(c) for c in classification.categories))
        run.event("CLASSIFIED", {"rule_ids": ["R-06", "R-07"], "categories": classification.categories,
                                 "code_categories": classification.code_categories,
                                 "llm_categories": classification.llm_categories,
                                 "fraud_signal_sources": classification.fraud_signal_sources,
                                 "llm_confidence": classification.llm_confidence, "route": classification.route,
                                 "escalations": classification.escalations, "artifact": a_cls})
        if rerouted_from is not None:
            run.event("ROUTE_V2_APPLIED", {"rule_id": "R-07.V2", "classifier_route": rerouted_from,
                                           "route": classification.route, "categories": classification.categories,
                                           "why": "category set is non-empty and within PAYMENT_HISTORY, "
                                                  "ACCOUNT_STATUS, BALANCE: investigated in one case (R-07 v2)"})
        run.move(S.CLASSIFIED, reason=str(classification.route))
    _link_repeat(run, received, classification)
    _link_cross_channel(run, received, classification)
    _block_step(run)

    run.add_reasons(classification.escalations, "classify")
    route = Route(classification.route)
    if route == Route.ESCALATE_FRAUD:
        run.add_reasons([E.ID_FRAUD_SUSPECTED], "classify")
        with run.conn.transaction():
            run.fields(priority=FRAUD_PRIORITY)
        _identity_steps(run)
        _finish(run, outcome=Outcome.ESCALATED)
        _auto_handoff(run)
        return
    if route == Route.ESCALATE_MULTI_ISSUE:
        run.add_reasons([E.MULTI_ISSUE], "classify")
        _finish(run, outcome=Outcome.ESCALATED)
        return
    if route == Route.ESCALATE_CLASS_CONFLICT:
        run.add_reasons([E.CLASS_CONFLICT], "classify")
        _finish(run, outcome=Outcome.ESCALATED)
        return
    if route == Route.OUT_OF_SCOPE:
        _finish(run, outcome=Outcome.OUT_OF_SCOPE)
        return
    with run.conn.transaction():
        run.move(S.INVESTIGATING, reason=str(route))

    # ---- 3 claims -> months -> evidence -> comparison
    run.step = "claims"
    extracted = run.llm("extract_claims", deps.extract_claims, d, run.budget)
    claims = []
    if extracted is None:
        with run.conn.transaction():
            run.log_step("CLAIM_EXTRACTION", "MODEL", "Identify the consumer's factual claims", "UNAVAILABLE",
                         detail="claim extraction unavailable (model down); a person must read the letter")
    if extracted is not None:
        claims, c_esc = extracted
        claims = list(claims)
        run.add_reasons(c_esc, "extract_claims")
        guard = not claims and _has_consumer_narrative(d)
        if guard:   # defence in depth: a letter we extracted nothing from must never be verified (R-10 B1)
            run.add_reasons([E.CLAIM_UNRESOLVED], "no_claims_guard")
        with run.conn.transaction():
            run.flush_model_calls("extract_claims")
            a = run.artifact(ArtifactKind.CLAIMS, claims)
            run.event("CLAIMS_EXTRACTED", {"rule_id": "R-11", "claims": len(claims),
                                           "escalations": tuple(c_esc or ()), "no_claims_guard": guard,
                                           "artifact": a})
            has_text = bool(d.attachments) or bool(_strip(d.free_text))
            run.log_step("CLAIM_EXTRACTION", "MODEL", "Identify the consumer's factual claims",
                         "FOUND" if claims else ("NOT_FOUND" if has_text else "NOT_APPLICABLE"),
                         detail=(f"{len(claims)} claim(s) identified" if claims else
                                 "no claims identified" + ("; escalated for a person to read" if guard else "")
                                 if has_text else "no letter or free text"))
    evidence = _investigate(run, claims)

    # ---- 4 mapping + decision
    run.step = "map_claims"
    if claims and not run.llm_down:
        mapped_res = run.llm("map_claims", deps.map_claims, claims, evidence, run.budget)
        if mapped_res is not None:
            mapped, m_esc = mapped_res
            claims = list(mapped)
            run.add_reasons(m_esc, "map_claims")
            with run.conn.transaction():
                run.flush_model_calls("map_claims")
                a = run.artifact(ArtifactKind.CLAIMS, claims)
                run.event("CLAIMS_MAPPED", {"rule_id": "R-11", "claims": len(claims),
                                            "findings": [str(c.finding) if c.finding else None for c in claims],
                                            "escalations": tuple(m_esc or ()), "artifact": a})
                for c in claims:
                    run.log_step("CLAIM_MAPPING", "MODEL", f"Map claim {c.claim_id} to evidence",
                                 "FOUND" if c.evidence_ids else "NOT_FOUND", evidence_ids=c.evidence_ids,
                                 detail=f"finding {c.finding or 'none'}" + (f": {c.reason}" if c.reason else ""))
    run.step = "category_checks"
    _category_checks(run, claims, evidence)
    run.step = "decide"
    decision = _decide(run, claims, evidence)

    # ---- 5 draft
    run.step = "draft"
    fraudish = _fraud_flavoured(run)
    if fraudish:   # G-a2 (PM 2026-12-08): no draft on any fraud-flavoured or blocked case
        with run.conn.transaction():
            run.event("DRAFT_SKIPPED", {"rule_id": "G-a2", "why": fraudish})
    if not run.llm_down and not fraudish:
        draft = run.llm("draft", deps.draft_narrative, decision, claims, evidence, run.budget)
        if draft is not None:
            if not draft.valid:
                run.add_reasons([E.DRAFT_INVALID], "draft")
            with run.conn.transaction():
                run.flush_model_calls("draft")
                a = run.artifact(ArtifactKind.DRAFT, draft)
                run.event("DRAFT_GENERATED", {"rule_ids": ["R-12", "R-13"], "valid": draft.valid,
                                              "validator_errors": draft.validator_errors,
                                              "attempts": draft.attempts, "sentences": len(draft.sentences),
                                              "template_library_version": draft.template_library_version,
                                              "artifact": a})
    if any(r not in run.decided_with and r not in decision.escalation_reasons for r in run.reasons):
        decision = _decide(run, claims, evidence)   # final decision reflects every upstream reason

    # ---- 6 final state
    _finish(run, outcome=Outcome(decision.outcome))


def _investigate(run: _Run, claims: list) -> list:
    """Disputed months, evidence and comparison (deterministic, R-08/R-09). Returns evidence."""
    d, deps = run.dispute, run.deps
    run.step = "evidence"
    from disputes.rules import evidence as evidence_rules
    # PM ruling 2026-12-08 (5): months in account-status / account-date claims ("opened in March 2019") do not widen
    # the disputed months (R-08); R-60 compares the furnished dates in DATES_CHECK. Payment-history months still do.
    claim_months = evidence_rules.widening_claim_months(claims)
    date_claim_months = sorted({m for c in claims for m in (c.months or ())} - claim_months)
    months = list(deps.disputed_months(d, claim_months))     # R-08: ACDV ∪ claim months (every category)
    run.months = months
    run.months_defaulted = False
    # PM ruling 2026-12-08 (1): a BALANCE-only case naming no month uses the latest SoR cycle on or before the
    # ACDV date received as the reported cycle (R-61); none such -> MONTHS_UNDETERMINED as before.
    default_month = None
    if not months and _balance_only(run):
        from disputes.rules.balance import default_reported_month
        acct = deps.sor.get_account(d.account_number) if d.account_number else None
        default_month = default_reported_month((acct or {}).get("cycles") if isinstance(acct, dict) else None,
                                               d.date_received)
        if default_month:
            months = [default_month]
            run.months = months
            run.months_defaulted = True
    # G-b1: a payment-history month named only in the letter widens the payment-history comparison.
    if _has_ph(run):
        letter_only = sorted(set((deps.letter_months or evidence_rules.letter_months)(d)) - set(months))
    else:
        letter_only = []
    compared = sorted(set(months) | set(letter_only)) if letter_only else months
    if not compared:
        run.add_reasons([E.MONTHS_UNDETERMINED], "evidence")
    evidence = list(deps.gather_evidence(d, deps.sor, compared, run.now))
    run.step = "compare"
    comparisons = list(deps.compare_months(compared, evidence))
    run.comparisons = comparisons
    with run.conn.transaction():
        a_ev = run.artifact(ArtifactKind.EVIDENCE, evidence)
        run.event("EVIDENCE_GATHERED", {
            "rule_id": "R-08", "disputed_months": compared, "claim_months": sorted(claim_months),
            "letter_only_months": letter_only, "letter_months_rule_id": "G-b1" if letter_only else None,
            "date_claim_months_not_widened": date_claim_months,
            "balance_default_month": default_month,
            "balance_default_month_rule": "PM ruling 2026-12-08 (1)" if default_month else None,
            "items": [{"evidence_id": e.evidence_id, "kind": e.kind, "source": e.source, "sha256": e.sha256}
                      for e in evidence], "artifact": a_ev})
        a_cmp = run.artifact(ArtifactKind.COMPARISON, comparisons)
        run.event("MONTHS_COMPARED", {"rule_id": "R-09", "results": {c.month: str(c.result) for c in comparisons},
                                      "artifact": a_cmp})
        _sor_steps(run, evidence, comparisons, compared, payment_history=_has_ph(run))
        if E.MONTHS_UNDETERMINED in run.reasons:
            run.fields(escalation_reasons=[r.value for r in run.reasons])
    return evidence


def _intake_steps(run: _Run, intake, findings, too_many: bool) -> None:
    """R-54: the ACDV and every attachment, as received."""
    d = run.dispute
    run.log_step("ACDV_FIELDS", "ACDV", "Check the bureau request fields (R-02)",
                 "FOUND" if intake.valid else "UNAVAILABLE",
                 detail="required fields present" if intake.valid else "; ".join(intake.errors)[:500])
    by_id = {str(getattr(f, "attachment_id", "")): f for f in findings}
    if not d.attachments:
        run.log_step("ATTACHMENT", "ACDV", "Read every attachment", "NOT_APPLICABLE", detail="no attachments")
    for a in d.attachments or ():
        f = by_id.get(str(a.attachment_id))
        ok = f is None or f.readable
        reason = ", ".join(getattr(f, "reasons", ()) or ()) if f is not None else None
        run.log_step("ATTACHMENT", "ACDV", f"Read attachment {a.attachment_id}", "FOUND" if ok else "UNAVAILABLE",
                     evidence_ids=(f"EV-ATT-{a.attachment_id}",),
                     detail=f"{a.media_type or 'unknown type'}, {a.page_count or 0} page(s)"
                            + ("" if ok else f": unreadable ({reason or 'no extractable text'})"))
    if too_many:
        run.log_step("ATTACHMENT", "ACDV", "Read every attachment", "UNAVAILABLE",
                     detail=f"more than {run.cfg.max_attachments_per_case} attachments")


NO_MONTH_DETAIL = "no disputed month identified"


def _sor_steps(run: _Run, evidence: list, comparisons: list, months: list, *, payment_history: bool = True) -> None:
    """R-54: every system-of-record source consulted, with NOT_FOUND where a lookup returned nothing.
    PAYMENT_PROFILE is logged only when payment history is an investigated category (or the category is
    unknown because classification was unavailable): the month comparison is still stored, and decide()
    ignores it when PAYMENT_HISTORY is absent."""
    ids = {e.evidence_id: e for e in evidence}
    has_acct = "EV-ACCOUNT" in ids
    no_acct = "no account with this number in the system of record"
    run.log_step("SOR_ACCOUNT", "SYSTEM_OF_RECORD", "Look up the account", "FOUND" if has_acct else "NOT_FOUND",
                 evidence_ids=("EV-ACCOUNT",) if has_acct else (), detail="" if has_acct else no_acct)
    cycles = sorted(i for i in ids if i.startswith("EV-CYCLE-"))
    txns = sum(len((ids[i].content or {}).get("ledger_transactions") or ()) for i in cycles)
    # PM ruling 2026-12-11 (b): with the account found but no disputed month identified there is no window to read
    # and nothing to compare, so the window and profile steps are NOT_APPLICABLE ("no disputed month identified"),
    # not NOT_FOUND. MONTHS_UNDETERMINED escalates the case; rule N2 keeps a required step at NOT_APPLICABLE from
    # ever letting it verify.
    no_month = has_acct and not months
    run.log_step("LEDGER_WINDOW", "SYSTEM_OF_RECORD", "Read cycle and ledger records for the disputed months ±2",
                 "FOUND" if cycles else ("NOT_APPLICABLE" if no_month else "NOT_FOUND"), evidence_ids=cycles,
                 detail=(f"{len(cycles)} cycle record(s), {txns} ledger transaction(s) for {', '.join(months) or 'no months'}"
                         if cycles else (no_acct if not has_acct else
                                         NO_MONTH_DETAIL if no_month else "no cycle records in the window")))
    results = {str(c.result) for c in comparisons}
    if no_month and not comparisons:
        prof = "NOT_APPLICABLE"
    elif not comparisons or not has_acct:
        prof = "NOT_FOUND"
    elif "NO_DATA" in results:
        prof = "NOT_FOUND"
    elif "MISMATCH" in results:
        prof = "MISMATCH"
    else:
        prof = "MATCH"
    if payment_history:
        run.log_step("PAYMENT_PROFILE", "SYSTEM_OF_RECORD", "Compare the reported payment rating with days past due",
                     prof, evidence_ids=(["EV-PROFILE"] if "EV-PROFILE" in ids else [])
                     + sorted({i for c in comparisons for i in (c.evidence_ids or ())}),
                     detail="; ".join(f"{c.month} {c.result}" for c in comparisons)
                     or (NO_MONTH_DETAIL if prof == "NOT_APPLICABLE" else "no months to compare"))
    for kind, stype, label in (("note", "NOTES_STRUCTURED", "structured notes"),
                               ("free_text_note", "NOTES_FREE_TEXT", "free-text notes")):
        found = sorted(e.evidence_id for e in evidence if e.kind == kind)
        run.log_step(stype, "SYSTEM_OF_RECORD", f"Read the account's {label}", "FOUND" if found else "NOT_FOUND",
                     evidence_ids=found,
                     detail=f"{len(found)} note(s)" if found else (no_acct if not has_acct else f"no {label}"))
    furn = ids.get("EV-FURNISHING")
    if furn is None:
        run.log_step("FURNISHING_RECORD", "SYSTEM_OF_RECORD", "Read which bureaus the account is furnished to",
                     "NOT_FOUND", detail=no_acct if not has_acct else "no furnishing record for this account")
    else:
        c = furn.content or {}
        to = c.get("furnished_to") or []
        # R-63: a direct dispute has no requesting bureau, so there is no sending-CRA check to fail (PR #56 UX must-fix 4).
        direct = not c.get("sending_cra")
        ok = direct or bool(c.get("sending_cra_furnished"))
        run.log_step("FURNISHING_RECORD", "SYSTEM_OF_RECORD", "Read which bureaus the account is furnished to",
                     "FOUND" if ok else "MISMATCH", evidence_ids=("EV-FURNISHING",),
                     detail=f"furnished to {len(to)} bureau(s): {', '.join(to)}"
                            + ("; direct dispute, no requesting bureau" if direct else "")
                            + ("" if ok else f"; the requesting bureau {c.get('sending_cra')} is not among them"))


# --------------------------------------------------------------------------- batch 2: R-07 v2, R-60, R-61
_V2_REROUTABLE = ("ESCALATE_MULTI_ISSUE", "OUT_OF_SCOPE")


def _route_v2(classification):
    """R-07 v2 (roadmap §4b "Shared changes"): a category set that is non-empty and within {PAYMENT_HISTORY,
    ACCOUNT_STATUS, BALANCE} is investigated in one case. The classifier may still apply v1 routing (several
    categories -> MULTI_ISSUE, a single non-PH category -> OUT_OF_SCOPE); those two routes are lifted to
    INVESTIGATE here, and only when there is no fraud signal and no other classification escalation. Fraud and
    class-conflict routes are never changed. Returns (classification, original route or None). The change is
    audited (ROUTE_V2_APPLIED). Since `agents.classify.route` applies R-07 v2 itself this is a guard only: it
    changes nothing for the built-in classifier and acts only on an injected classifier (Deps.classify) that
    still routes v1; it writes ROUTE_V2_APPLIED only when it actually changes a route."""
    from disputes.domain import Category
    from disputes.rules.categories import is_investigable
    try:
        route = Route(classification.route)
        cats = frozenset(Category(c) for c in classification.categories)
    except (ValueError, TypeError, AttributeError):
        return classification, None
    if route.value not in _V2_REROUTABLE or not is_dataclass(classification):
        return classification, None
    if Category.IDENTITY_FRAUD in cats or getattr(classification, "fraud_signal_sources", ()) or not is_investigable(cats):
        return classification, None
    if any(E(r) != E.MULTI_ISSUE for r in (classification.escalations or ())):
        return classification, None
    return replace(classification, route=Route.INVESTIGATE, escalations=()), route.value


def _has_ph(run: _Run) -> bool:
    """Payment history is investigated (or unknown: classification unavailable, so keep every PH step)."""
    c = run.classification
    if c is None:
        return True
    return any(str(x) == "PAYMENT_HISTORY" for x in (c.categories or ()))


def _balance_only(run: _Run) -> bool:
    """An INVESTIGATE route whose only category is BALANCE (PM ruling 2026-12-08 (1))."""
    c = run.classification
    if c is None or Route(c.route) != Route.INVESTIGATE:
        return False
    return {str(x) for x in (c.categories or ())} == {"BALANCE"}


def _category_checks(run: _Run, claims: list, evidence: list) -> None:
    """R-60 / R-61: run each investigated non-PH category's checker once, store the checks (artifact
    CATEGORY_CHECKS, insert-only and versioned), audit them and log the R-54 steps. decide() consumes them."""
    from disputes.domain import Category
    from disputes.rules.categories import is_investigable
    c = run.classification
    if c is None:
        return
    cats = frozenset(Category(x) for x in c.categories)
    if Route(c.route) != Route.INVESTIGATE or not is_investigable(cats):
        return
    todo = [x for x in (Category.ACCOUNT_STATUS, Category.BALANCE) if x in cats]
    if not todo:
        return
    checks = []
    for cat in todo:
        if cat == Category.ACCOUNT_STATUS:
            from disputes.rules import status as st
            fn = run.deps.check_status or st.check_status
            checks.append(fn(months=list(run.months), evidence=list(evidence), claims=list(claims)))
        else:
            from disputes.rules import balance as bal
            fn = run.deps.check_balance or bal.check_balance
            checks.append(fn(months=list(run.months), evidence=list(evidence), claims=list(claims),
                             tolerance_cents=int(run.cfg.balance_tolerance_cents),
                             payment_lag_days=int(run.cfg.payment_claim_lag_days),
                             months_defaulted=bool(getattr(run, "months_defaulted", False))))
    run.category_checks = tuple(checks)
    from disputes.rules.outcome import RULES_VERSION
    with run.conn.transaction():
        a = run.artifact(ArtifactKind.CATEGORY_CHECKS, {
            "rules_version": RULES_VERSION, "balance_tolerance_cents": int(run.cfg.balance_tolerance_cents),
            "payment_claim_lag_days": int(run.cfg.payment_claim_lag_days),
            "months_defaulted": bool(getattr(run, "months_defaulted", False)),
            "disputed_months": list(run.months), "checks": list(checks)})
        run.event("CATEGORY_CHECKED", {
            "rule_ids": [("R-60" if str(k.category) == "ACCOUNT_STATUS" else "R-61") for k in checks],
            "rules_version": RULES_VERSION, "categories": [k.category for k in checks],
            "results": {str(k.category): {f"{r.field}@{r.cycle_month}": str(r.result) for r in k.rows} for k in checks},
            "escalations": [{"category": k.category, "rule_id": f.rule_id, "reason": f.reason,
                             "evidence_ids": f.evidence_ids} for k in checks for f in k.escalations],
            "corrections": [x for k in checks for x in k.corrections],
            "balance_tolerance_cents": int(run.cfg.balance_tolerance_cents),
            "payment_claim_lag_days": int(run.cfg.payment_claim_lag_days), "artifact": a})
        for k in checks:
            if str(k.category) == "ACCOUNT_STATUS":
                _status_steps(run, k, evidence)
            else:
                _balance_steps(run, k)


def _row_words(rows: list[dict]) -> str:
    return "; ".join(f"{r.get('label')} ({r.get('cycle_label')}): reported {r.get('reported')}, our record "
                     f"{r.get('record')}, {str(r.get('result_words') or '').lower()}" for r in rows)


def _status_steps(run: _Run, k, evidence: list) -> None:
    """R-54 / AC-60.5: STATUS_HISTORY, REPORTED_STATUS, DATES_CHECK (stage note r60-status hook 5)."""
    rule_ids = {f.rule_id for f in k.escalations}
    acct = next((e for e in evidence if e.evidence_id == "EV-ACCOUNT"), None)
    content = (acct.content or {}) if acct is not None and isinstance(acct.content, dict) else {}
    hist = content.get("status_history")
    if acct is None:
        res, det = "NOT_FOUND", "no account with this number in the system of record"
    elif "R-60.HISTORY_CONFLICT" in rule_ids:
        res, det = "CONFLICT", "two status history entries on one date with different statuses (R-60.HISTORY_CONFLICT)"
    elif isinstance(hist, list) and hist:
        res, det = "FOUND", f"{len(hist)} status history entr{'y' if len(hist) == 1 else 'ies'}"
    else:
        res, det = "NOT_FOUND", "no status history for this account"
    run.log_step("STATUS_HISTORY", "SYSTEM_OF_RECORD", "Read the account's status history", res,
                 evidence_ids=("EV-ACCOUNT",) if acct is not None else (), detail=det)
    view = k.view or {}
    vrows = list(view.get("rows") or []) + list(view.get("other_rows") or [])
    st_rows = [r for r in k.rows if r.field == "account_status"]
    results = {str(r.result) for r in st_rows}
    res = ("UNAVAILABLE" if not st_rows or "NO_DATA" in results else "MISMATCH" if "MISMATCH" in results else "MATCH")
    words = _row_words([r for r in vrows if r.get("field") == "account_status"])
    run.log_step("REPORTED_STATUS", "SYSTEM_OF_RECORD", "Compare the furnished status with our status as of each cycle",
                 res, evidence_ids=sorted({i for r in st_rows for i in r.evidence_ids}),
                 detail=((words + ". ") if words else "")
                 + ("Escalated: policy-heavy status (R-60.POLICY_STATUS). " if "R-60.POLICY_STATUS" in rule_ids else "")
                 + ("Policy event in the disputed period (R-60.POLICY_EVENT). " if "R-60.POLICY_EVENT" in rule_ids else "")
                 + "The compliance condition code is a placeholder and is not compared.")
    d_rows = [r for r in k.rows if r.field != "account_status"]
    results = {str(r.result) for r in d_rows}
    res = ("CONFLICT" if "R-60.DOFD_MISMATCH" in rule_ids else
           "UNAVAILABLE" if not d_rows or "NO_DATA" in results else "MISMATCH" if "MISMATCH" in results else "MATCH")
    words = _row_words([r for r in vrows if r.get("field") != "account_status" and r.get("result") != "MATCH"])
    run.log_step("DATES_CHECK", "SYSTEM_OF_RECORD", "Compare the furnished dates opened, closed, first delinquency and paid",
                 res, evidence_ids=sorted({i for r in d_rows for i in r.evidence_ids}),
                 detail=(words or f"{len(d_rows)} date value(s) compared, all matching")
                 + (". The date of first delinquency is never changed by the system (R-60.DOFD_MISMATCH)"
                    if "R-60.DOFD_MISMATCH" in rule_ids else ""))


_BAL_UNAVAILABLE = ("R-61.EVIDENCE_MISSING", "R-61.NO_AGREED_BALANCE", "R-61.LEDGER_INCOMPLETE", "R-61.LEDGER_MALFORMED")
_BAL_CONFLICT = ("R-61.LEDGER_UNRECONCILED", "R-61.CYCLE_CONFLICT")


def _balance_steps(run: _Run, k) -> None:
    """R-54 / AC-61.5: BALANCE_RECON (LEDGER_WINDOW is logged with the shared SoR steps)."""
    rule_ids = {f.rule_id for f in k.escalations}
    results = {str(r.result) for r in k.rows}
    if rule_ids & set(_BAL_UNAVAILABLE):
        res = "UNAVAILABLE"
    elif rule_ids & set(_BAL_CONFLICT):
        res = "CONFLICT"
    elif "MISMATCH" in results:
        res = "MISMATCH"
    elif "NO_DATA" in results or not k.rows:
        res = "UNAVAILABLE"
    else:
        res = "MATCH"
    view = k.view or {}
    ev = {i for r in k.rows for i in r.evidence_ids} | {i for f in k.escalations for i in f.evidence_ids}
    ev |= {i for p in view.get("postings") or () for i in p.get("evidence_ids") or ()}
    rules = sorted(rule_ids)
    lag = (f" Claimed payments are matched to postings within {view.get('payment_lag_days')} days (placeholder)."
           if view.get("claims") else "")
    run.log_step("BALANCE_RECON", "SYSTEM_OF_RECORD",
                 "Reconcile the ledger to our cycle balance and compare the reported balance and amount past due",
                 res, evidence_ids=sorted(ev),
                 detail=str(view.get("headline") or "") + lag + (f" Rules: {', '.join(rules)}." if rules else ""))


NARRATIVE_MIN_WORDS = 25


def _has_consumer_narrative(d) -> bool:
    """True when the consumer sent a letter with enough text to contain claims. A letter we could
    not extract a single claim from is a model miss, not evidence that nothing was claimed."""
    words = sum(len((a.extracted_text or "").split()) for a in (d.attachments or ()))
    return words >= NARRATIVE_MIN_WORDS


def _recheck_suspicion(run: _Run) -> None:
    """R-14: intake runs the detector before any model call, so a model flag raised later
    (classify / claims) is applied here by re-running the detector with llm_flag=True."""
    budget = getattr(run, "budget", None)
    if budget is None or getattr(run, "llm_flag_applied", False) or not getattr(budget, "suspicious_flag", False):
        return
    run.llm_flag_applied = True
    suspicion = run.deps.detect_suspicious(run.dispute, getattr(run, "attachment_findings", ()), llm_flag=True)
    with run.conn.transaction():
        a = run.artifact(ArtifactKind.SUSPICION, suspicion)
        run.fields(suspicion_level=str(suspicion.level))
        run.event("SUSPICION_CHECKED", {"rule_id": "R-14", "level": suspicion.level, "llm_flag": True,
                                        "patterns_version": suspicion.patterns_version,
                                        "matches": len(suspicion.matches), "artifact": a})


def _decide(run: _Run, claims: list, evidence: list):
    _recheck_suspicion(run)
    upstream = tuple(r for r in run.reasons)
    budget = getattr(run, "budget", None)
    extra = {"category_checks": run.category_checks} if run.category_checks else {}
    from disputes.investigation import log as inv
    with run.conn.transaction():   # explicit: never leave an implicit transaction open on the worker connection
        steps = inv.steps_for(run.conn, tenant_id=run.tenant_id, case_id=run.case_id)
    if steps:   # R-54.NOTHING_FOUND (rules 2.1.0): decide() sees what the log found and did not find
        extra["investigation_steps"] = tuple((s["step_type"], s["result"]) for s in steps
                                             if s["step_type"] != inv.MANUAL)
    decision = run.deps.decide(classification=run.classification, comparisons=run.comparisons,
                               evidence=evidence, claims=claims, upstream_escalations=upstream,
                               llm_note_flag=bool(getattr(budget, "note_conflict", False)), **extra)
    run.decision = decision
    run.decided_with = upstream
    run.add_reasons(decision.escalation_reasons, "decide")
    with run.conn.transaction():
        a = run.artifact(ArtifactKind.DECISION, decision)
        run.fields(proposed_outcome=str(decision.outcome))
        run.log_step("RULE_EVALUATION", "RULES", "Apply the outcome rules (R-10)",
                     {"VERIFIED_AS_REPORTED": "MATCH", "MODIFY": "MISMATCH", "ESCALATED": "CONFLICT"}.get(
                         str(decision.outcome), "FOUND"),
                     evidence_ids=sorted({i for f in decision.firings for i in (f.evidence_ids or ())}),
                     detail=f"rules {decision.rules_version}: " + "; ".join(
                         f"{f.rule_id} {f.result}" for f in decision.firings)[:500])
        run.event("RULE_EVALUATED", {"rule_id": "R-10", "rules_version": decision.rules_version,
                                     "table_versions": decision.table_versions, "outcome": decision.outcome,
                                     "escalation_reasons": decision.escalation_reasons,
                                     "corrections": decision.corrections, "firings": decision.firings,
                                     "upstream_escalations": upstream, "artifact": a})
    return decision


def _deterministic_only(run: _Run, claims: list) -> None:
    """LLM down before routing: still compute evidence + comparison so the reviewer sees them."""
    _investigate(run, claims)
    with run.conn.transaction():
        run.log_step("PRIOR_DISPUTES", "PLATFORM", "Look for earlier disputes on this account", "UNAVAILABLE",
                     detail="not checked: the dispute category is unknown (classification unavailable)")
        run.log_step("CLAIM_EXTRACTION", "MODEL", "Identify the consumer's factual claims", "UNAVAILABLE",
                     detail="claim extraction unavailable (model down); a person must read the letter")


def _link_repeat(run: _Run, received: date | None, classification) -> None:
    acct = _strip(run.dispute.account_number)
    action = "Look for earlier disputes on this account"
    if not acct or received is None:
        with run.conn.transaction():
            run.log_step("PRIOR_DISPUTES", "PLATFORM", action, "NOT_APPLICABLE",
                         detail="no account number or received date to search by")
        return
    with run.conn.transaction():
        prior = [p for p in repo.prior_cases_for_account(run.conn, tenant_id=run.tenant_id, account_number=acct)
                 if p["case_id"] != run.case_id]
        if not prior:
            run.log_step("PRIOR_DISPUTES", "PLATFORM", action, "NOT_FOUND", detail="no earlier dispute on this account")
            return
        hit = run.deps.find_repeat(date_received=received, categories={str(c) for c in classification.categories},
                                   prior_cases=prior, window_days=run.cfg.repeat_window_days)
        if not hit:
            run.log_step("PRIOR_DISPUTES", "PLATFORM", action, "NOT_FOUND",
                         detail=f"{len(prior)} earlier dispute(s) on the account, none of the same type within "
                                f"{run.cfg.repeat_window_days} days")
            return
        run.log_step("PRIOR_DISPUTES", "PLATFORM", action, "FOUND",
                     detail=f"repeat of {hit['case_id']} (outcome "
                            f"{hit.get('final_outcome') or hit.get('proposed_outcome') or 'pending'})")
        run.fields(repeat_of_case_id=hit["case_id"])
        intake = repo.latest_artifact(run.conn, tenant_id=run.tenant_id, case_id=run.case_id,
                                      kind=ArtifactKind.INTAKE)
        data = dict(intake["data"]) if intake else {}
        data["repeat_of_case_id"] = hit["case_id"]
        a = run.artifact(ArtifactKind.INTAKE, data)
        run.event("REPEAT_LINKED", {"rule_id": "R-04.REPEAT", "repeat_of_case_id": hit["case_id"],
                                    "prior_proposed_outcome": hit.get("proposed_outcome"),
                                    "prior_final_outcome": hit.get("final_outcome"),
                                    "window_days": run.cfg.repeat_window_days, "artifact": a})


def _link_cross_channel(run: _Run, received: date | None, classification) -> None:
    """R-66 item 3 / AC-63.2: link an ACDV and a DIRECT dispute on the same account and category received within
    cfg.cross_channel_window_days of each other (either order). Links only; R-64 reads the link later."""
    from disputes import direct_cases as dc
    acct = _strip(run.dispute.account_number)
    if run.dispute.channel not in (CHANNEL_ACDV, CHANNEL_DIRECT) or not acct or received is None:
        return
    window = run.cfg.cross_channel_window_days
    with run.conn.transaction():
        prior = [p for p in repo.prior_cases_for_account(run.conn, tenant_id=run.tenant_id, account_number=acct)
                 if p["case_id"] != run.case_id]
        hits = dc.cross_channel_matches(channel=run.dispute.channel, received=received,
                                        categories={str(c) for c in classification.categories},
                                        prior_cases=prior, window_days=window)
        action = "Look for the same dispute through the other channel (direct or bureau)"
        if not hits:
            run.log_step("PRIOR_DISPUTES", "PLATFORM", action, "NOT_FOUND",
                         detail=f"no {'bureau' if run.dispute.channel == CHANNEL_DIRECT else 'direct'} dispute of "
                                f"the same type on this account within {window} days")
            return
        words = []
        for h in hits:
            pc = h["case"]
            dc.link(run.conn, tenant_id=run.tenant_id, case_id=run.case_id, linked_case_id=pc["case_id"],
                    kind="CROSS_CHANNEL", rule_id=dc.CROSS_RULE_ID,
                    basis={"account_last4": acct[-4:], "shared_categories": h["shared"],
                           "days_apart": h["days_apart"], "window_days": window,
                           "this_channel": run.dispute.channel, "other_channel": pc.get("channel")})
            words.append(f"{pc['case_id']} ({pc.get('channel')}{', ' + pc['cra'] if pc.get('cra') else ''}, "
                         f"{h['days_apart']} days apart)")
        run.log_step("PRIOR_DISPUTES", "PLATFORM", action, "FOUND",
                     detail=f"{len(hits)} linked case{'s' if len(hits) != 1 else ''}: " + "; ".join(words))


def _finish(run: _Run, outcome: Outcome | None = None) -> None:
    """Final state: ESCALATED if any reason, else OUT_OF_SCOPE or DRAFT_READY."""
    run.step = "finish"
    with run.conn.transaction():
        cur = run.state()
        upd = {"escalation_reasons": [r.value for r in run.reasons]}
        if run.reasons:
            target = S.ESCALATED
            if run.decision is None:
                upd["proposed_outcome"] = Outcome.ESCALATED.value
        elif outcome == Outcome.OUT_OF_SCOPE:
            target = S.OUT_OF_SCOPE
            upd["proposed_outcome"] = Outcome.OUT_OF_SCOPE.value
        else:
            target = S.DRAFT_READY
        run.fields(**upd)
        detail = {"escalation_reasons": [r.value for r in run.reasons], "reason_sources": run.reason_sources}
        if run.decision is not None:
            detail["firings"] = run.decision.firings
            detail["rules_version"] = run.decision.rules_version
        if cur != target.value:
            run.move(target, reason=",".join(r.value for r in run.reasons) or str(outcome or target), detail=detail)


def _fraud_flavoured(run: _Run) -> list[str]:
    """G-a2: the fraud signals present on the case (code, keyword, denial pattern, model class, block registry)."""
    why = [f"signal:{s}" for s in (getattr(run.classification, "fraud_signal_sources", None) or ())]
    why += [r.value for r in run.reasons if r in (E.ID_FRAUD_SUSPECTED, E.BLOCKED_ACCOUNT)]
    return why


def _block_step(run: _Run) -> None:
    """R-62 item 2b-c: every case looks up the block registry; an active block escalates BLOCKED_ACCOUNT."""
    from disputes import blocks
    acct = _strip(run.dispute.account_number)
    with run.conn.transaction():       # never leave an implicit transaction open on the worker's connection
        active = blocks.active_for(run.conn, tenant_id=run.tenant_id, account_number=acct)
        run.log_step("BLOCK_REGISTRY", "PLATFORM", "Look up identity-theft blocks on the account",
                     "FOUND" if active else "NOT_FOUND",
                     detail="; ".join(f"active block {b['block_id']}: {blocks.scope_words(b)} for "
                                      f"{', '.join(b['cras'])} since {b['received_date']}" for b in active)
                     or ("no active identity-theft block" if acct else "no account number"))
    if active:
        run.add_reasons([E.BLOCKED_ACCOUNT], "block_registry")


def _identity_steps(run: _Run) -> None:
    """R-62 item 4: the IDENTITY_FRAUD checks before the handoff. Values are compared, never written down."""
    from disputes_core.contracts import identity_digest
    acct_no = _strip(run.dispute.account_number)
    try:
        acct = run.deps.sor.get_account(acct_no) if acct_no else None
        err = None
    except Exception as e:  # noqa: BLE001 - a SoR outage leaves the steps unrecorded, so the handoff waits
        acct, err = None, type(e).__name__
    with run.conn.transaction():
        if err:
            for st, action in (("RED_FLAGS", "Compare identity fields with the system of record"),
                               ("ACCOUNT_OPENING", "Read how and when the account was opened")):
                run.log_step(st, "SYSTEM_OF_RECORD", action, "UNAVAILABLE", detail=f"system of record unavailable ({err})")
            return
        if acct is None:
            why = "no account with this number in the system of record"
            run.log_step("RED_FLAGS", "SYSTEM_OF_RECORD", "Compare identity fields with the system of record",
                         "NOT_FOUND", detail=why)
            run.log_step("ACCOUNT_OPENING", "SYSTEM_OF_RECORD", "Read how and when the account was opened",
                         "NOT_FOUND", detail=why)
            return
        c = acct.get("consumer") or {}
        sor_name = f"{c.get('first_name') or ''} {c.get('last_name') or ''}".strip().lower()
        got = dict(getattr(run.dispute, "identity_digest", ()) or ())
        ours = dict(identity_digest(acct_no, ssn=c.get("ssn"), dob=c.get("dob")))
        parts, differs = [], []
        name = (run.dispute.consumer_name or "").strip().lower()
        for field, words, a, b in (("name", "name", name or None, sor_name or None),
                                   ("ssn_last4", "SSN last 4", got.get("ssn_last4"), ours.get("ssn_last4")),
                                   ("dob", "date of birth", got.get("dob"), ours.get("dob"))):
            if a is None or b is None:
                parts.append(f"{words} not available to compare")
            elif a == b:
                parts.append(f"{words} matches")
            else:
                parts.append(f"{words} differs")
                differs.append(field)
        parts.append("address not held in the system of record")
        run.log_step("RED_FLAGS", "SYSTEM_OF_RECORD", "Compare identity fields with the system of record",
                     "MISMATCH" if differs else "MATCH", detail="; ".join(parts))
        opened = acct.get("open_date")
        chan = acct.get("application_channel")
        run.log_step("ACCOUNT_OPENING", "SYSTEM_OF_RECORD", "Read how and when the account was opened",
                     "FOUND" if opened else "NOT_FOUND",
                     detail=(f"opened {opened}" if opened else "no open date on file")
                     + (f" through {chan}" if chan else "; application channel not held in the system of record"))


def _auto_handoff(run: _Run) -> None:
    """R-42 / Q14: a case routed ID_FRAUD_SUSPECTED is handed to the client automatically, with no draft,
    once the IDENTITY_FRAUD required steps are recorded (R-62 AC-62.5); otherwise it waits for a person."""
    from disputes import handoff
    from disputes.investigation import log as inv
    with run.conn.transaction():       # never leave an implicit transaction open on the worker's connection
        missing = inv.identity_steps_missing(run.conn, tenant_id=run.tenant_id, case_id=run.case_id)
        if missing:
            run.event("CLIENT_HANDOFF_WAITING", {"rule_id": "R-62", "missing_steps": [m["step_type"] for m in missing]})
            return
        if run.state() == S.ESCALATED and not handoff.open_for(run.conn, tenant_id=run.tenant_id,
                                                                case_id=run.case_id):
            handoff.open_handoff(run.conn, tenant_id=run.tenant_id, case_id=run.case_id,
                                 reason="ID_FRAUD_SUSPECTED", actor_id=SYSTEM)


def _escalate_on_error(run: _Run, exc: Exception) -> None:
    """Fail safe: record the error and escalate. Re-raises only if the DB itself fails here."""
    if run.conn.info.transaction_status == psycopg.pq.TransactionStatus.INERROR:
        run.conn.rollback()
    tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
    with run.conn.transaction():
        if run.budget is not None:
            run.flush_model_calls(run.step)
        run.event("PIPELINE_ERROR", {"step": run.step, "error_type": type(exc).__name__,
                                     "error": str(exc)[:2000], "traceback_sha256": sha256_hex("".join(tb))})
        run.fields(escalation_reasons=[r.value for r in run.reasons])
        cur = run.state()
        if state_machine.can_transition(cur, S.ESCALATED):
            run.move(S.ESCALATED, reason="SYSTEM_ERROR",
                     detail={"step": run.step, "error_type": type(exc).__name__,
                             "escalation_reasons": [r.value for r in run.reasons]})


def escalate_stuck_case(conn, *, tenant_id: str, control_number: str | None, error: str) -> str | None:
    """Worker fail-safe hook: if a case for this control number exists and is still in an
    automated pre-review state, escalate it. Returns the case_id escalated, or None."""
    if not control_number:
        return None
    with conn.transaction():
        case = repo.find_case_by_control_number(conn, tenant_id=tenant_id, control_number=control_number.strip())
        if case is None or case["state"] not in (S.RECEIVED, S.CLASSIFIED, S.INVESTIGATING):
            return None
        append_event(conn, tenant_id=tenant_id, case_id=case["case_id"], event_type="PIPELINE_ERROR",
                     actor_type=ActorType.SYSTEM, actor_id=SYSTEM, actor_role=None,
                     payload={"step": "worker", "error": error[:2000]})
        state_machine.transition(conn, tenant_id=tenant_id, case_id=case["case_id"], to=S.ESCALATED,
                                 actor_type=ActorType.SYSTEM, actor_id=SYSTEM, reason="SYSTEM_ERROR",
                                 detail={"step": "worker"})
        return case["case_id"]


__all__ = ["Deps", "PipelineResult", "default_deps", "process_dispute", "NonSyntheticRefused",
           "escalate_stuck_case"]
