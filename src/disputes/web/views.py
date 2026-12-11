"""Presentation models for the templates. OWNER: web agent. No writes here.

All untrusted text (letters, free text, notes) is passed to Jinja2 as plain strings and rendered
with autoescape on; quote highlights are built as segment lists, never as HTML strings (ADR-007).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone

from disputes.db import repo
from disputes.demo import labels as demo_labels
from disputes.domain import ArtifactKind, CaseState as S, Role
from disputes.web import casedata as cd
from disputes.web.pii import mask_account

OPEN_STATES = [s.value for s in (S.RECEIVED, S.CLASSIFIED, S.INVESTIGATING, S.DRAFT_READY, S.ESCALATED,
                                 S.IN_REVIEW, S.AWAITING_SECOND_APPROVAL, S.APPROVED)]
COMPLETED_STATES = [S.SUBMITTED_STUB.value, S.OUT_OF_SCOPE.value]
# PM ruling 2026-12-11: an ATTACHED follow-up is closed but is not a dispute of its own: it is neither open nor
# completed, the portal does not count or list it (the joined case is the dispute) and it has no SLA.
UNCOUNTED_STATES = [S.ATTACHED.value]

STATE_LABELS = {
    "RECEIVED": "Received", "CLASSIFIED": "Classified", "OUT_OF_SCOPE": "Out of scope",
    "INVESTIGATING": "Investigating", "DRAFT_READY": "Draft ready", "ESCALATED": "Escalated",
    "IN_REVIEW": "In review", "AWAITING_SECOND_APPROVAL": "Awaiting 2nd approval", "APPROVED": "Approved",
    "SUBMITTED_STUB": "Submitted (stub)", "ATTACHED": "Attached",
}
OUTCOME_LABELS = {"VERIFIED_AS_REPORTED": "Verified as reported", "MODIFY": "Modify", "DELETE": "Delete",
                  "ESCALATED": "Escalated", "OUT_OF_SCOPE": "Out of scope"}
CLOCK_LABELS = {"ON_TRACK": "On track", "AT_RISK": "At risk", "BREACHED": "Breached"}
# UXF-1 (docs/ux/uxf-chips-and-escalated-copy.md): from the furnisher's side; the enum stays in the export.
FINDING_LABELS = {"CONTRADICTED": "Our record holds", "SUPPORTED": "Consumer is right: correct it",
                  "NOT_ADDRESSABLE": "Records can't tell"}
MONTH_LABELS = {"MATCH": "Matches", "MISMATCH": "Differs", "NO_DATA": "No record"}


def label(kind: str, v) -> str:
    if kind == "reason":   # UX re-check F5: queue chips in plain words, never the raw code
        return QUEUE_REASON_LABELS.get(v) or REASON_LABELS.get(v) or str(v or "—").replace("_", " ").capitalize()
    table = {"state": STATE_LABELS, "outcome": OUTCOME_LABELS, "clock": CLOCK_LABELS, "finding": FINDING_LABELS,
             "month": MONTH_LABELS}[kind]
    return table.get(v, v or "—")


# Queue chip words (UX re-check F5, 2026-12-11; the portal's wording). Other reasons use REASON_LABELS.
QUEUE_REASON_LABELS = {"DOC_UNREADABLE": "Document can't be read", "MONTHS_UNDETERMINED": "Disputed months unclear"}


# ---------------------------------------------------------------- highlights
def highlight_segments(text: str, spans: list[tuple[int, int, str]]) -> list[dict]:
    """Split `text` into [{text, claim_id|None}] with each (start, end, claim_id) span marked.
    Overlapping or out-of-range spans are clipped; text is never interpreted as markup."""
    text = text or ""
    out, pos = [], 0
    for start, end, cid in sorted((s for s in spans if s[0] is not None), key=lambda s: (s[0], s[1])):
        start, end = max(start, pos), min(end, len(text))
        if start >= end:
            continue
        if start > pos:
            out.append({"text": text[pos:start], "claim_id": None})
        out.append({"text": text[start:end], "claim_id": cid})
        pos = end
    if pos < len(text):
        out.append({"text": text[pos:], "claim_id": None})
    return out


def sources_with_highlights(b: cd.CaseBundle) -> list[dict]:
    dispute = b.get(ArtifactKind.DISPUTE) or {}
    texts = []
    if dispute.get("free_text"):
        texts.append({"source_id": "FREE_TEXT", "title": "ACDV free text", "text": dispute["free_text"],
                      "sha256": None})
    for a in b.attachments:
        texts.append({"source_id": a["attachment_id"], "title": a["file_name"], "text": a["extracted_text"],
                      "sha256": a["sha256"]})
    by_src: dict[str, list] = {}
    for c in b.claims:
        if c.get("span"):
            by_src.setdefault(c["source_id"], []).append((c["span"][0], c["span"][1], c["claim_id"]))
    for t in texts:
        t["segments"] = highlight_segments(t["text"], by_src.get(t["source_id"], []))
    return texts


# ---------------------------------------------------------------- deadline ruler
def local_today() -> date:
    """Today in the due-date zone (intake.clock.zone), so panels agree with the deadline clock."""
    from disputes.intake.clock import zone
    return datetime.now(timezone.utc).astimezone(zone()).date()


def deadline_ruler(case: dict, today: date | None = None) -> dict | None:
    rec, due, tgt = case.get("date_received"), case.get("response_due_date"), case.get("internal_target_date")
    if not (rec and due) or due <= rec:
        return None
    today = today or local_today()
    span = (due - rec).days

    def pct(d):
        return None if d is None else max(0.0, min(100.0, (d - rec).days * 100.0 / span))
    return {"received": rec, "due": due, "target": tgt, "today": today, "target_pct": pct(tgt),
            "today_pct": pct(today), "days_to_due": (due - today).days,
            "days_to_target": (tgt - today).days if tgt else None, "past_due": today > due,
            # One value for the chip and the sentence (UX audit): an open case past its due date shows
            # BREACHED even if the periodic clock refresh has not run yet.
            "clock": "BREACHED" if today > due and case.get("state") not in COMPLETED_STATES + UNCOUNTED_STATES
            else case.get("clock_state")}


# ---------------------------------------------------------------- escalations with R-29 rule IDs
def escalation_rows(b: cd.CaseBundle) -> list[dict]:
    decision = b.get(ArtifactKind.DECISION) or {}
    firings = decision.get("firings") or []
    intake = b.get(ArtifactKind.INTAKE) or {}
    cls = b.get(ArtifactKind.CLASSIFICATION) or {}
    reasons = list(dict.fromkeys(list(b.case.get("escalation_reasons") or []) + list(decision.get(
        "escalation_reasons") or []) + list(intake.get("escalations") or []) + list(cls.get("escalations") or [])))
    rows = []
    for r in reasons:
        fs = [f for f in firings if f.get("result") == r]
        origin = ("decision" if fs else "intake" if r in (intake.get("escalations") or [])
                  else "classification" if r in (cls.get("escalations") or []) else "pipeline")
        out_fs = []
        for f in fs:
            pe = policy_event_words(f) if f.get("rule_id") == POLICY_EVENT_RULE else None
            out_fs.append({"rule_id": f["rule_id"], "rule_version": f.get("rule_version"),
                           "evidence_ids": f.get("evidence_ids") or [], "detail": f.get("detail"),
                           # UX F3: plain words for a policy event ("Settled 13 Jun 2026"), the source kept muted
                           "words": pe["short"] if pe else None, "source": pe["source"] if pe else None,
                           "policy": pe})
        policy_only = bool(out_fs) and all(f["policy"] for f in out_fs)
        rows.append({"reason": r, "origin": origin, "firings": out_fs,
                     "label": "Policy event" if policy_only else REASON_LABELS.get(r, r.replace("_", " ").capitalize()),
                     "policy_only": policy_only})
    return rows


# ---------------------------------------------------------------- UX F2/F3: policy events in plain words
POLICY_EVENT_RULE = "R-60.POLICY_EVENT"
_POLICY_DETAIL = re.compile(r"^([A-Z_]+) (\d{4}-\d{2}-\d{2}|\(no date\)) \((.{1,80})\)$")


def policy_event_words(f: dict) -> dict | None:
    """R-60.POLICY_EVENT firing detail ("SETTLED 2026-06-13 (status history H3)", written by rules.status) to
    {"short": "Settled 13 Jun 2026", "sentence": "settled 13 Jun 2026, inside the disputed period", "source"}.
    Labels come from the account_status_map table; None when the detail does not parse (the raw detail is shown)."""
    m = _POLICY_DETAIL.match(str(f.get("detail") or ""))
    if not m:
        return None
    from disputes import reference
    entries = {e["code"]: e for e in reference.load("account_status_map")["entries"]}
    e = entries.get(m.group(1))
    if e is None:
        return None
    day = ""
    if m.group(2) != "(no date)":
        d = date.fromisoformat(m.group(2))
        day = f"{d.day} {_MON[d.month - 1]} {d.year}"
    where = "inside the disputed period" if e.get("kind") == "STATUS" else "on file"
    short = e["label"] + (f" {day}" if day else "")
    return {"short": short, "sentence": f"{short[:1].lower() + short[1:]}, {where}", "source": m.group(3)}


# ---------------------------------------------------------------- UX review PR #53 must-fix 2: plain "Triggered by"
_DOFD_DETAIL = re.compile(r"^(\d{4}-\d{2}): reported date of first delinquency (\d{4}-\d{2}-\d{2}|blank) vs "
                          r"(?:our record (\d{4}-\d{2}-\d{2}|blank)|(no date in our record));")
_STATUS_DETAIL = re.compile(r"^(\d{4}-\d{2}): reported (.{1,60}?) vs our record (.{1,60}?); a policy-heavy status")
_BLANK_PART = re.compile(r"(\w{3}) (\d{4}) cycle: we report (date opened|date closed|date paid|date of first "
                         r"delinquency) (\d{1,2} \w{3} \d{4}), our record has none")


def _day_words(iso: str | None) -> str | None:
    try:
        d = date.fromisoformat(str(iso))
    except ValueError:
        return None
    return f"{d.day} {_MON[d.month - 1]} {d.year}"


def cycles_words(months: list[str]) -> str:
    """["2026-04", "2026-05"] -> "Apr and May 2026 cycles"; across years "Dec 2025 and Jan 2026 cycles"."""
    ms = sorted(dict.fromkeys(m for m in months if m))
    if not ms:
        return ""
    if len({m[:4] for m in ms}) == 1:
        names = [_MON[int(m[5:7]) - 1] for m in ms]
        body = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return f"{body} {ms[0][:4]} cycle{'s' if len(ms) > 1 else ''}"
    names = [month_words(m) for m in ms]
    return ", ".join(names[:-1]) + " and " + names[-1] + " cycles"


def r60_trigger_words(firings: list[dict]) -> list[str]:
    """R-60 firings in plain words for the Decision panel's "Triggered by" line, one sentence per distinct pair of
    values, the cycles grouped: "Date of first delinquency: we report 3 Feb 2026, our record says 7 Dec 2025 (Apr
    and May 2026 cycles)". Parses the details rules.status writes; a detail that does not parse is left out
    (the caller then falls back to the raw text)."""
    groups: dict[tuple, list[str]] = {}
    for f in firings:
        rid, det = f.get("rule_id"), str(f.get("detail") or "")
        if rid == "R-60.DOFD_MISMATCH" and (m := _DOFD_DETAIL.match(det)):
            rep = _day_words(m.group(2)) or "none"
            rec = "has none" if m.group(4) or m.group(3) in (None, "blank") else f"says {_day_words(m.group(3))}"
            groups.setdefault(("Date of first delinquency", f"we report {rep}", f"our record {rec}"), []).append(m.group(1))
        elif rid == "R-60.POLICY_STATUS" and (m := _STATUS_DETAIL.match(det)):
            groups.setdefault(("Status", f"we report {m.group(2)}", f"our record says {m.group(3)}"), []).append(m.group(1))
        elif rid == "R-60.RECORD_BLANK":
            for m in _BLANK_PART.finditer(det):
                ym = f"{m.group(2)}-{_MON.index(m.group(1)) + 1:02d}" if m.group(1) in _MON else ""
                field = m.group(3)[:1].upper() + m.group(3)[1:]
                groups.setdefault((field, f"we report {m.group(4)}", "our record has none"), []).append(ym)
    return [f"{k[0]}: {k[1]}, {k[2]} ({cycles_words(ms)})" for k, ms in groups.items()]


_OUTCOME_REASONS = re.compile(r"^precedence: escalation > MODIFY > VERIFY; reasons ([A-Z_,]+)$")


def outcome_words(f: dict) -> str | None:
    """R-10.OUTCOME detail "precedence: escalation > MODIFY > VERIFY; reasons EVIDENCE_CONFLICT,CLAIM_UNRESOLVED"
    in the chips' words (REASON_LABELS): "Escalated (an escalation comes before Modify and Verify): Our records
    disagree; A claim needs a finding". None when the detail is not that form."""
    m = _OUTCOME_REASONS.match(str(f.get("detail") or ""))
    if not m:
        return None
    labels = list(dict.fromkeys(REASON_LABELS.get(r, r.replace("_", " ").capitalize())
                                for r in m.group(1).split(",") if r))
    return "Escalated (an escalation comes before Modify and Verify): " + "; ".join(labels)


def outcome_firings(b: cd.CaseBundle) -> list[dict]:
    d = b.get(ArtifactKind.DECISION) or {}
    return [{**f, "words": outcome_words(f) if f.get("rule_id") == "R-10.OUTCOME" else None}
            for f in (d.get("firings") or []) if f.get("result") == d.get("outcome")]


# ---------------------------------------------------------------- evidence rendering
def evidence_rows(b: cd.CaseBundle, reveal: bool = False) -> list[dict]:
    out = []
    for e in b.evidence:
        content = e.get("content") or {}
        fields = []
        acct = str(b.case.get("account_number") or "")
        for k, v in content.items() if isinstance(content, dict) else []:
            v = v if isinstance(v, (str, int, float, bool)) or v is None else json.dumps(v, sort_keys=True,
                                                                                      ensure_ascii=False)
            if acct and not reveal and isinstance(v, str) and acct in v:   # UXF-4: masked unless revealed
                v = v.replace(acct, mask_account(acct))
            fields.append((k, v))
        out.append({**e, "fields": fields})
    return out


REVEAL_ROLES = (Role.SPECIALIST, Role.SUPERVISOR, Role.AUDITOR)   # UXF-4 PM ruling; CLIENT_VIEWER never
EVENT_LABELS = {"CASE_FIELD_REVEALED": "Account number shown", "INVESTIGATION_STEP": "Investigation step"}


def timeline(conn, case: dict, *, client_view: bool = False) -> list[dict]:
    evs = repo.audit_events_for_case(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
    out = []
    for e in evs:
        p = e["payload"] or {}
        if client_view and e["event_type"] != "STATE_CHANGED":
            continue
        out.append({"event_id": e["event_id"], "at": e["occurred_at"], "type": e["event_type"],
                    "type_label": ("Consumer contact shown" if e["event_type"] == "CASE_FIELD_REVEALED"
                                   and p.get("field") == "consumer_contact" else
                                   EVENT_LABELS.get(e["event_type"],
                                                    e["event_type"].replace("_", " ").lower().capitalize())),
                    "actor": None if client_view else e["actor_id"],
                    "actor_role": e["actor_role"] if not client_view else (
                        "Our analyst team" if e["actor_type"] == "HUMAN" else "Platform"),
                    "from": p.get("from"), "to": p.get("to"),
                    "action": p.get("action"), "reason": None if client_view else (p.get("reason_text") or p.get("reason"))})
    return out


def available_actions(case: dict, role: Role) -> list[str]:
    st = case["state"]
    acting = role in (Role.SPECIALIST, Role.SUPERVISOR, Role.ADMIN)
    sup = role in (Role.SUPERVISOR, Role.ADMIN)
    acts = []
    if not acting:
        return acts
    if st == S.IN_REVIEW.value:
        acts += ["edit", "approve", "escalate", "out_of_scope"]
    if st == S.DRAFT_READY.value:
        acts += ["escalate"]
    if st == S.ESCALATED.value and sup:
        acts += ["take", "out_of_scope"]
    if st == S.AWAITING_SECOND_APPROVAL.value:
        if role == Role.SUPERVISOR:
            acts += ["second_approve", "reject_second"]
        acts += ["escalate"]
    if st == S.SUBMITTED_STUB.value and sup:
        acts += ["reopen"]
    return acts


def handoff_view(conn, case: dict, role: Role) -> dict:
    """R-42 panel data: the open handoff (if any), closed history, and what this role may do."""
    from disputes import handoff
    hist = handoff.history(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
    open_ = next((h for h in hist if h["closed_at"] is None), None)
    closed_state = case["state"] in handoff.CLOSED_STATES
    lab = lambda h: {**h, "reason_label": handoff.REASON_LABELS.get(h["reason"], h["reason"])}  # noqa: E731
    from disputes.investigation import log as inv
    missing = []
    if role == Role.SUPERVISOR and not open_ and not closed_state and inv.is_fraud_case(case):   # AC-62.5, UX-62.4
        missing = [{"label": m["label"], "anchor": f"missing-{m['step_type'].lower()}"}
                   for m in inv.identity_steps_missing(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])]
    return {"open": lab(open_) if open_ else None, "history": [lab(h) for h in hist if h["closed_at"] is not None],
            "missing": missing,
            "can_open": role == Role.SUPERVISOR and not open_ and not closed_state,
            "can_close": role == Role.SUPERVISOR and bool(open_),
            "reasons": [(r, handoff.REASON_LABELS[r]) for r in handoff.REASONS]}


def case_view(conn, b: cd.CaseBundle, *, role: Role, cfg) -> dict:
    w = cd.working_state(b)
    prior = None
    if b.case.get("repeat_of_case_id"):
        try:
            prior = repo.get_case(conn, tenant_id=b.case["tenant_id"], case_id=b.case["repeat_of_case_id"])
        except repo.NotFound:
            prior = None
    sd = cd.system_draft(b)
    from disputes.web import categories_view as cv
    mc = cv.strip(b)
    return {
        "mc": mc, "verdict": cv.verdict(b, mc),
        # UX review PR #51 item 11: category names in words, strip order when there is a strip
        "categories_words": (mc or {}).get("categories_words") or cv.category_words(b.case.get("categories") or ()),
        "working_groups": cv.correction_groups(w.get("corrections") or []),
        "case": b.case, "dispute": b.get(ArtifactKind.DISPUTE) or {},
        "intake": b.get(ArtifactKind.INTAKE) or {}, "suspicion": b.get(ArtifactKind.SUSPICION) or {},
        "classification": b.get(ArtifactKind.CLASSIFICATION) or {}, "decision": b.get(ArtifactKind.DECISION) or {},
        "evidence": evidence_rows(b), "comparison": b.get(ArtifactKind.COMPARISON) or [],
        "claims": cd.effective_claims(b, w), "sources": sources_with_highlights(b),
        "narrative": cd.narrative_sentences(b, w), "narrative_is_human": w.get("narrative") is not None,
        "system_draft": sd, "draft_failed": cd.draft_failed(b),
        "needs_human_narrative": cd.needs_human_narrative(b, w),
        "escalations": escalation_rows(b), "outcome_firings": outcome_firings(b),
        "ruler": None if b.case["state"] in UNCOUNTED_STATES else deadline_ruler(b.case),   # ATTACHED: no SLA
        "prior": prior,
        "proposal": cd.proposal(b), "working": w, "departs": cd.departs_from_proposal(b, w),
        "blockers": (["Resolved by handing to the client and recording a block, not by approval."]
                     if _is_fraud(b.case) else   # UX review of #45
                     cd.approval_blockers(b, narrative_max_words=cfg.narrative_max_words, w=w,
                                          checklist_skip=cfg.investigation_checklist_skip,
                                          blocked=bool(block_banner(conn, b.case))))
        if b.case["state"] == S.IN_REVIEW.value else [],
        "results_letter_blocked": b.case["state"] == S.IN_REVIEW.value and b.case.get("channel") == "DIRECT"
        and not _is_fraud(b.case),   # UX re-check F3: cd.DIRECT_BLOCKER is in `blockers`
        "missing_findings": cd.claims_needing_finding(b, w),
        "reviews": [r["data"] | {"at": r["created_at"], "version": r["version"]} for r in b.reviews],
        "packages": [{**r["data"], "at": r["created_at"], "sha256": r["data_sha256"]} for r in b.packages],
        "attachments": b.attachments, "actions": available_actions(b.case, role),
        "account_masked": mask_account(b.case.get("account_number")),
        "can_reveal": role in REVEAL_ROLES, "revealed": False,
        "timeline": timeline(conn, b.case),
        "demo": demo_labels.label_for(conn, tenant_id=b.case["tenant_id"], case_id=b.case["case_id"]),
        "inv": investigation_panel(b, role=role, skip=cfg.investigation_checklist_skip),
        "corr": corrections_panel(conn, b.case),
        "alert": alert_banner(conn, b.case, role),
        "esc": escalation_panel(conn, b, role),
        "handoff": handoff_view(conn, b.case, role),
        "blocks": block_banner(conn, b.case),
        "block_form": block_form_view(conn, b.case, role,
                                      handoff_open=bool(cd_handoff_open(conn, b.case)),
                                      furnished=_furnished_to(b)),
    }


def cd_handoff_open(conn, case: dict):
    from disputes import handoff
    return handoff.open_for(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])


def _furnished_to(b) -> list[str] | None:
    for e in b.get(ArtifactKind.EVIDENCE) or []:
        if e.get("evidence_id") == "EV-FURNISHING":
            return list((e.get("content") or {}).get("furnished_to") or []) or None
    return None


# ---------------------------------------------------------------- R-54 investigation panel (UX note §2-§4)
from disputes.investigation.log import PLAIN_LABELS as STEP_LABELS  # noqa: E402
SOURCE_LABELS = {
    "ACDV": "Bureau request", "e-OSCAR": "Bureau request", "SYSTEM_OF_RECORD": "System of record",
    "mock_sor": "System of record", "LLM": "Letter reader (model)", "MODEL": "Letter reader (model)", "model:demo": "Letter reader (model)", "RULES": "Outcome rules", "rules": "Outcome rules",
    "PLATFORM": "Dispute history", "platform": "Dispute history", "CLIENT_SERVICING": "Client servicing team",
    "CLIENT_COLLECTIONS": "Client collections team", "DOCUMENT_REQUEST": "Document request", "OTHER": "Other",
}
RESULT_LABELS = {"FOUND": "Found", "MATCH": "Matches", "NOT_APPLICABLE": "Not applicable",
                 "NOT_FOUND": "Nothing found", "MISMATCH": "Differs", "CONFLICT": "Sources disagree",
                 "UNAVAILABLE": "Couldn't check"}
RESULT_STYLE = {"FOUND": "neutral", "MATCH": "neutral", "NOT_APPLICABLE": "plain", "NOT_FOUND": "amber",
                "MISMATCH": "red", "CONFLICT": "red", "UNAVAILABLE": "red"}
RULE_PROPOSES = {"MATCH": "Proposes Verify", "MISMATCH": "Proposes Modify", "CONFLICT": "Proposes escalation"}
EXCEPTION_RESULTS = ("NOT_FOUND", "MISMATCH", "CONFLICT", "UNAVAILABLE")
CATEGORY_WORDS = {"PAYMENT_HISTORY": "payment history", "IDENTITY_FRAUD": "identity fraud",
                  "BALANCE": "balance", "ACCOUNT_STATUS": "account status", "OWNERSHIP": "account ownership"}
MANUAL_RESULTS = ("FOUND", "NOT_FOUND", "MATCH", "MISMATCH")
MANUAL_STEP_ROLES = (Role.SPECIALIST, Role.SUPERVISOR)
MANUAL_STEP_STATES = (S.IN_REVIEW.value, S.ESCALATED.value, S.AWAITING_SECOND_APPROVAL.value)


def _step_label(s: dict) -> str:
    t = s["step_type"]
    if t == "MANUAL_CHECK":
        base = "Manual check: " + SOURCE_LABELS.get(s.get("source"), "other source")
        return base + (f" (covers {STEP_LABELS.get(s['covers_step_type'], 'a step')})" if s.get("covers_step_type") else "")
    if t == "ATTACHMENT" and s.get("evidence_ids"):
        return "Attachment " + s["evidence_ids"][0].removeprefix("EV-ATT-")
    return STEP_LABELS.get(t, t.replace("_", " ").capitalize())


def _when(at) -> str:
    if isinstance(at, datetime):
        return at.astimezone(timezone.utc).strftime("%-d %b %H:%M")
    return str(at or "")


def investigation_panel(b: cd.CaseBundle, *, role: Role, skip: str = "") -> dict:
    """View model for the /ops investigation panel: exceptions first, tally, blockers, manual step form."""
    from disputes.investigation import log as inv
    cats = b.case.get("categories") or ()
    has_letter = inv.has_letter_or_free_text(b.get(ArtifactKind.DISPUTE) or {})
    required = inv.checklist(cats, has_letter=has_letter, skip=skip)
    req_types = {e["step_type"] for e in required}
    missing = inv.missing_required(b.steps, cats, has_letter=has_letter, skip=skip)
    unavailable = {s["step_type"] for s in b.steps if s["result"] == "UNAVAILABLE"}
    routine = inv.nothing_found_is_normal()
    rows = []
    for s in b.steps:
        human = s["actor_type"] == "HUMAN"
        result, style = RESULT_LABELS.get(s["result"], s["result"]), RESULT_STYLE.get(s["result"], "neutral")
        exception = s["result"] in EXCEPTION_RESULTS
        if s["step_type"] in routine and s["result"] == "NOT_FOUND":
            result, style, exception = "None on file", "neutral", False
        if s["step_type"] == "RULE_EVALUATION":       # a proposal, never an exception (UX review of PR #30)
            result, style, exception = RULE_PROPOSES.get(s["result"], result), "neutral", False
        rows.append({
            "anchor": f"step-{s['seq']}", "seq": s["seq"], "label": _step_label(s),
            "source": SOURCE_LABELS.get(s["source"], s["source"].replace("_", " ").capitalize()),
            "result": result, "style": style,
            "required": s["step_type"] in req_types or (s.get("covers_step_type") in req_types),
            "exception": exception or human, "human": human,
            "evidence": list(s.get("evidence_ids") or ()), "detail": s.get("detail") or "",
            "by": f"{s['actor_id']} ({(s.get('actor_role') or '').lower()})" if human else "System",
            "when": _when(s.get("at"))})
    gaps = [{"step_type": m["step_type"], "anchor": f"missing-{m['step_type'].lower()}",
             "label": STEP_LABELS.get(m["step_type"], m["label"]),
             "why": "Couldn't check" if m["step_type"] in unavailable else "Not recorded yet"} for m in missing]
    cat_words = ", ".join(CATEGORY_WORDS.get(str(c), str(c).replace("_", " ").lower()) for c in cats) or "this dispute type"
    can_add = role in MANUAL_STEP_ROLES and b.case["state"] in MANUAL_STEP_STATES
    return {
        "rows": rows, "exceptions": [r for r in rows if r["exception"]], "total": len(rows), "missing": gaps,
        "required_total": len(required), "required_recorded": len(required) - len(gaps), "category": cat_words,
        "blocked": bool(gaps), "can_add": can_add,
        "covers_options": [(g["step_type"], g["label"]) for g in gaps],
        "sources": [(s, SOURCE_LABELS[s]) for s in inv.MANUAL_SOURCES],
        "results": [(r, RESULT_LABELS[r]) for r in MANUAL_RESULTS],
        "min_chars": inv.MANUAL_MIN_CHARS,
    }


# ---------------------------------------------------------------- UXF-2 escalated case, specialist view
REASON_LABELS = {
    "INTAKE_INVALID": "Bureau request is incomplete", "DOC_UNREADABLE": "An attachment can't be read",
    "BREACHED": "Past the bureau due date", "CLASS_CONFLICT": "Dispute type is unclear",
    "ID_FRAUD_SUSPECTED": "Possible identity theft", "MULTI_ISSUE": "More than one issue",
    "MONTHS_UNDETERMINED": "Disputed months are unclear", "EVIDENCE_MISSING": "A record we need is missing",
    "EVIDENCE_CONFLICT": "Our records disagree", "CLAIM_UNRESOLVED": "A claim needs a finding",
    "QUOTE_UNLOCATED": "A quote can't be found in the letter", "UNADDRESSED_CLAIM": "A claim needs a finding",
    "DRAFT_INVALID": "The draft response failed its checks", "LLM_UNAVAILABLE": "The letter reader was unavailable",
    "SYSTEM_ERROR": "A system error stopped processing",
    "BLOCKED_ACCOUNT": "Identity-theft block on the account",
}
_NEXT = {
    "ID_FRAUD_SUSPECTED": "identity theft cases go to the client's fraud team",
    "BLOCKED_ACCOUNT": "a supervisor decides; a blocked account is never verified",
    "BREACHED": "a supervisor decides today",
    "CLAIM_UNRESOLVED": "add a finding or a manual step, and the supervisor approves",
    "UNADDRESSED_CLAIM": "add a finding or a manual step, and the supervisor approves",
    "INTAKE_INVALID": "a supervisor checks the request with the bureau",
    "DOC_UNREADABLE": "a supervisor checks the request with the bureau",
    "MULTI_ISSUE": "a supervisor splits or decides it",
    "CLASS_CONFLICT": "a supervisor splits or decides it",
}
_CLAIM_REASONS = ("CLAIM_UNRESOLVED", "UNADDRESSED_CLAIM", "QUOTE_UNLOCATED", "EVIDENCE_MISSING")
_PLAIN = re.compile(r"[A-Za-z0-9 ,.;:'()/\-]{3,160}")
_NEXT_DEFAULT = "a supervisor reviews it and returns it to you with a decision"
_NEXT_ORDER = ("ID_FRAUD_SUSPECTED", "BREACHED", "MULTI_ISSUE", "CLASS_CONFLICT", "INTAKE_INVALID", "DOC_UNREADABLE",
               "CLAIM_UNRESOLVED", "UNADDRESSED_CLAIM")


def _short_dt(at) -> str:
    if not isinstance(at, datetime):
        return ""
    return at.astimezone(timezone.utc).strftime("%-d %b, %H:%M") + " UTC"


def due_days_text(due) -> str | None:
    """'due today' / 'N days left' / 'N days past due' against the local business day (UXF-2)."""
    if not isinstance(due, date):
        return None
    days = (due - local_today()).days
    if days == 0:
        return "due today"
    if days > 0:
        return f"{days} day{'s' if days != 1 else ''} left"
    return f"{-days} day{'s' if days != -1 else ''} past due"


def escalation_panel(conn, b: cd.CaseBundle, role: Role) -> dict | None:
    """Who holds an escalated case, why, and what happens next (UXF-2). None unless ESCALATED."""
    if b.case["state"] != S.ESCALATED.value:
        return None
    rows = escalation_rows(b)
    reasons = [r["reason"] for r in rows]
    evs = repo.audit_events_for_case(conn, tenant_id=b.case["tenant_id"], case_id=b.case["case_id"])
    esc = [e for e in evs if e["event_type"] == "STATE_CHANGED" and (e["payload"] or {}).get("to") == S.ESCALATED.value]
    last = esc[-1] if esc else None
    by = "the system" if not last or last["actor_type"] != "HUMAN" else f"{last['actor_id']} ({(last['actor_role'] or '').lower()})"
    at = last["occurred_at"] if last else b.case.get("updated_at") or b.case.get("created_at")
    lead = next((r for r in _NEXT_ORDER if r in reasons), reasons[0] if reasons else None)
    lead_row = next((r for r in rows if r["reason"] == lead), None)
    lead_fs = sorted(lead_row["firings"] if lead_row else [], key=lambda f: str(f.get("detail") or "").startswith(
        "raised upstream"))          # a rule's own detail (e.g. G-b2.NO_CLAIMS) before "raised upstream"
    detail = next((f.get("detail") for f in lead_fs if f.get("detail")), None)
    evidence = detail if detail and _PLAIN.fullmatch(detail) else None
    r60 = r60_trigger_words(lead_fs)     # UX review PR #53 must-fix 2: plain words, cycles grouped
    if r60:
        evidence = "; ".join(r60)
    if lead_row and lead_row["policy_only"]:     # UX F3: never the raw "SETTLED 2026-06-13" detail
        evidence = "; ".join(dict.fromkeys(f["source"] for f in lead_row["firings"] if f.get("source"))) or None
    nxt = _NEXT.get(lead, _NEXT_DEFAULT)
    due = b.case.get("response_due_date")
    days = (due - local_today()).days if isinstance(due, date) else None
    days_text = due_days_text(due)
    labels = []
    for row in rows:
        pes = [f["policy"] for f in row["firings"] if f.get("policy")]
        if row["policy_only"] and pes:   # UX F2: not "Our records disagree" when every field matches
            labels.append("A policy event needs a supervisor: " + "; ".join(p["sentence"] for p in pes))
        else:
            labels.append(row["label"])
    return {
        "holder": "With a supervisor", "by": by, "at": _short_dt(at),
        "reasons": labels,
        "evidence": evidence, "next": nxt, "due": due.strftime("%-d %b") if isinstance(due, date) else None,
        "days": days, "days_text": days_text, "can_note": role in (Role.SPECIALIST, Role.SUPERVISOR),
        "open_manual": lead in _CLAIM_REASONS,
    }


# ---------------------------------------------------------------- R-56 corrections (docs/ux/r56-r57-r59-design-notes.md)
_MON = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
CORRECTION_CHIP = {"GENERATED": "chip-soft", "CONFIRMED_NEXT_CYCLE": "clock-ON_TRACK chip",
                   "MISMATCH_NEXT_CYCLE": "clock-BREACHED chip", "CANCELLED": "chip-muted"}


def month_words(ym: str | None) -> str:
    try:
        return f"{_MON[int(ym[5:7]) - 1]} {ym[:4]}"
    except (TypeError, ValueError, IndexError):
        return ym or ""


def _day(d) -> str:
    return f"{d.day} {_MON[d.month - 1]}" if isinstance(d, (date, datetime)) else ""


from disputes.rating_labels import RATING_NOTE, RATING_WORDS as _PH_WORDS, rating_words  # noqa: E402,F401  (UXF-5: one table)


def change_lines(changes: list[dict]) -> list[str]:
    out = []
    for c in changes or []:
        if c.get("field") == "account":
            out.append("Account: reported → deleted")
        else:
            if (c.get("field") or "payment_rating") == "payment_rating":
                out.append(f"{month_words(c.get('month'))}: {rating_words(c.get('from'))} → {rating_words(c.get('to'))}")
            else:   # batch 2: status, dates and balances in plain words (corrections.value_words)
                from disputes.web.categories_view import correction_line
                out.append(correction_line(c))
    return out


def overdue_text(expected) -> str | None:
    """'Next cycle overdue · 3 days' when the expected next-cycle date has passed (UX review of #35)."""
    if not isinstance(expected, date):
        return None
    days = (local_today() - expected).days
    return f"Next cycle overdue · {days} day{'s' if days != 1 else ''}" if days > 0 else None


def corrections_panel(conn, case: dict, *, client: bool = False) -> dict | None:
    """R-56 panel for MODIFY or DELETE cases; None otherwise (no empty panel, UX-56.1)."""
    from disputes import corrections as co
    rows = co.for_case(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
    if not rows:
        return None
    t = co.tally(rows)

    def view(r):
        sor = r["channel"] == "SOR_UPDATE_INSTRUCTION"
        bureau = ("Your system of record" if client else "Client's system of record") if sor else co.cra_display(r["cra"])
        if r["cra"] and r["cra"] == case.get("cra"):
            bureau += " · sent the dispute"
        what = change_lines(r["changes"])
        if sor:
            what = [", ".join(month_words(m) for m in r["record"].get("months") or []) or "Account"]
            what[0] += f"; next cycle (expected {_day(r['expected_file_date'])})"
            if r["record"].get("furnishing_missing"):
                what.append(co.FURNISHING_MISSING)
        return {"id": r["correction_id"], "bureau": bureau, "how": co.CHANNEL_LABELS[r["channel"]], "what": what,
                "state": r["state"], "status": co.STATE_LABELS[r["state"]], "chip": CORRECTION_CHIP[r["state"]],
                "since": _day(r["state_at"]), "version": r["package_version"], "stub": r["channel"] == "AUD_STUB",
                "reason": r["state_reason"] if r["state"] == "CANCELLED" else None,
                "by": None if client else f"{r['state_by']} ({(r['state_role'] or '').lower()})"}

    current = [view(r) for r in rows if r["package_version"] == t["version"]]
    earlier: dict[int, list] = {}
    for r in rows:
        if r["package_version"] != t["version"]:
            earlier.setdefault(r["package_version"], []).append(view(r))
    exp = [r["expected_file_date"] for r in rows if r["package_version"] == t["version"] and r["cra"]
           and r["state"] in co.OPEN_STATES and r["expected_file_date"]]
    od = overdue_text(min(exp)) if exp else None
    heading = f"Corrections: {t['bureaus']} bureau{'s' if t['bureaus'] != 1 else ''}, {t['confirmed']} confirmed"
    heading += f"; next cycle overdue since {_day(min(exp))}" if od else " next cycle"
    sor_cur = next((r for r in rows if r["package_version"] == t["version"] and not r["cra"]), None)
    missing = co.FURNISHING_MISSING if sor_cur and sor_cur["record"].get("furnishing_missing") else None
    return {"tally": t, "heading": heading, "overdue": od, "rating_note": RATING_NOTE, "furnishing_missing": missing,
            "rows": current, "earlier": [{"version": v, "rows": rs, "cancelled": sum(x["state"] == "CANCELLED" for x in rs)}
                                         for v, rs in sorted(earlier.items())]}


# ---------------------------------------------------------------- R-57 re-reporting alerts (design note R-57)
def field_value_words(field, v) -> str:
    """A next-cycle value in words by field (payment rating, or a batch 2 status, date or balance field)."""
    from disputes.corrections import value_words
    if v == "not in file":
        return "not in the file"
    if (field or "payment_rating") == "payment_rating":
        return rating_words(v)
    return value_words(field, v)


def _field_words(field) -> str:
    from disputes.corrections import FIELD_LABELS
    return "" if (field or "payment_rating") == "payment_rating" else f" {FIELD_LABELS.get(field, field)}"


def alert_text(a: dict) -> dict:
    from disputes import corrections as co
    if a["kind"] == "BLOCKED_DATA":        # R-62 (design note: blocked-data alert)
        return {"head": f"Blocked data refurnished: {a['found']} to {co.cra_display(a['cra'])} in the "
                        f"{_day(a['file_date'])} file",
                "detail": "The account has an active identity-theft block for this bureau"}
    if a["kind"] == "REAPPEARED":
        head = "Re-reporting: account reappears after deletion"
        detail = f"Account reappears in the next-cycle file for {co.cra_display(a['cra'])}"
    else:
        found = field_value_words(a.get("field"), a["found"])
        what = f"{month_words(a['month'])}{_field_words(a.get('field'))}"
        head = f"Re-reporting: {what} back to {found}" if a["kind"] == "REVERTED" \
            else f"Re-reporting: {what} missing from the file"
        detail = f"Expected {field_value_words(a.get('field'), a['expected'])}, found {found}"
    return {"head": head, "detail": detail}


def alert_rows(conn, *, tenant_id: str) -> list[dict]:
    from disputes import corrections as co
    from disputes.cycle import open_alerts
    from disputes.web.pii import mask_account
    out = []
    for a in open_alerts(conn, tenant_id=tenant_id):
        ack = conn.execute("SELECT by_user, at FROM reporting_alert_notes WHERE alert_id = %s AND kind = 'ACKNOWLEDGE' "
                           "ORDER BY note_id DESC LIMIT 1", (a["alert_id"],)).fetchone()
        out.append({**a, **alert_text(a), "account": mask_account(a["account_number"]), "bureau": co.cra_display(a["cra"]),
                    "file_day": _day(a["file_date"]),
                    "with": f"Acknowledged by {ack['by_user']}, {_day(ack['at'])}" if ack else "Supervisor queue",
                    "blocked": a["kind"] == "BLOCKED_DATA"})
    out.sort(key=lambda r: not r["blocked"])     # UX-62.2: blocked-data alerts sort first among alerts
    return out


def alert_banner(conn, case: dict, role) -> dict | None:
    """The case page banner: open alerts (red) or, if none open, the latest closed one (green)."""
    from disputes import corrections as co
    from disputes.cycle import ACTION_ROLES, alerts_for_case
    rows = alerts_for_case(conn, tenant_id=case["tenant_id"], case_id=case["case_id"])
    if not rows:
        return None
    open_ = [r for r in rows if r["closed_at"] is None]
    items = []
    for a in open_:
        t = alert_text(a)
        if a["kind"] == "BLOCKED_DATA":
            items.append({**a, "text": f"{t['head']}. {t['detail']}; it should not be furnished.",
                          "expected_words": "not furnished", "found_words": a["found"],
                          "rechecked": _day(a["rechecked_at"]) if a["rechecked_at"] else None,
                          "raised": _day(a["raised_at"]) if a["raised_at"] else None,
                          "notes": [{**n, "day": _day(n["at"])} for n in a["notes"]]})
            continue
        if a["kind"] == "REAPPEARED":
            text = f"{t['detail']}. Expected the account to stay deleted."
        else:
            found = field_value_words(a.get("field"), a["found"])
            yr = f" {a['file_date'].year}" if a["file_date"].year != local_today().year else ""
            text = (f"Next-cycle file of {_day(a['file_date'])}{yr} (sha256 …{a['file_sha256'][-4:]}) "
                    f"still reports {month_words(a['month'])}{_field_words(a.get('field'))} as {found} to "
                    f"{co.cra_display(a['cra'])}. "
                    f"Expected {field_value_words(a.get('field'), a['expected'])} after this case's correction.")
        items.append({**a, "text": text, "expected_words": "deleted" if a["kind"] == "REAPPEARED"
                      else field_value_words(a.get("field"), a["expected"]),
                      "found_words": t["detail"].split("found ")[-1] if a["kind"] != "REAPPEARED" else "reported",
                      "rechecked": _day(a["rechecked_at"]) if a["rechecked_at"] else None,
                      "raised": _day(a["raised_at"]) if a["raised_at"] else None,
                      "notes": [{**n, "day": _day(n["at"])} for n in a["notes"]]})
    closed = None
    if not open_:
        last = rows[-1]
        closed = f"Correction held in the {_day(last['closed_file_date'])} file. Alert closed."
    return {"open": items, "closed": closed, "can_act": getattr(role, "value", role) in ACTION_ROLES}


_YM = re.compile(r"(?<![\d-])(\d{4})-(\d{2})(?![\d-])")
_YMD = re.compile(r"(?<![\d-])\d{4}-\d{2}-\d{2}(?![\d-])")
_PH = re.compile(r"\bPH_[A-Z0-9_]+\b")
_FINDING = re.compile(r"\bfinding (CONTRADICTED|SUPPORTED|NOT_ADDRESSABLE)\b:?\s*")
_MONTH_STATE = re.compile(r"\b(MISMATCH|MATCH|NO_DATA)\b")


_FIELD_CHANGE = re.compile(r"\b(account_status|date_opened|date_closed|date_paid|current_balance|amount_past_due): "
                           r"(\S*) (?:->|→) (\S*?)(?=[;,]|\s|$)")


def _field_change_words(m) -> str:
    from disputes.corrections import FIELD_LABELS, value_words
    f = m.group(1)
    return f"{FIELD_LABELS[f]}: {value_words(f, m.group(2) if m.group(2) != 'None' else None)} → " \
           f"{value_words(f, m.group(3))}"


def plain(text) -> str:
    """Machine detail lines in plain words (UX review of #42): 2026-11 → Nov 2026, PH_R30 → 30 days late,
    MISMATCH → differs, 'finding NOT_ADDRESSABLE: …' → "Records can't tell: …". Display only."""
    if not text:
        return text or ""
    s = str(text)
    s = _FIELD_CHANGE.sub(_field_change_words, s)     # batch 2: "current_balance: 265982 -> 259482" in words
    s = _FINDING.sub(lambda m: FINDING_LABELS[m.group(1)] + ": ", s)
    s = _PH.sub(lambda m: rating_words(m.group(0)), s)
    s = _MONTH_STATE.sub(lambda m: MONTH_LABELS[m.group(1)].lower(), s)
    s = _YMD.sub(lambda m: _day_words(m.group(0)) or m.group(0), s)   # UX review PR #53 item 7: 1 Oct 2024
    s = _YM.sub(lambda m: month_words(m.group(0)), s)
    return s


# UX review PR #53 item 6: export codes as words (the JSON keeps the codes)
OUTCOME_WORDS = {"VERIFIED_AS_REPORTED": "Verified as reported", "MODIFY": "Modify", "DELETE": "Delete",
                 "ESCALATED": "Escalated", "OUT_OF_SCOPE": "Out of scope"}
SOURCE_WORDS = {"SYSTEM": "by the system", "HUMAN": "by a reviewer", "MODEL": "by the letter reader"}


def code_words(code) -> str:
    """An outcome, escalation reason, finding source, month result or NOTE in words; unknown codes in lower-case
    words, never the raw enum. Display only."""
    c = str(code or "")
    if c in OUTCOME_WORDS:
        return OUTCOME_WORDS[c]
    if c in REASON_LABELS:
        return REASON_LABELS[c]
    if c in SOURCE_WORDS:
        return SOURCE_WORDS[c]
    if c in MONTH_LABELS:
        return MONTH_LABELS[c]
    if c == "NOTE":
        return "Note"
    return c.replace("_", " ").lower().capitalize() if c.isupper() else c


# ---------------------------------------------------------------- R-62 block registry (design note R-62)
def block_row(b: dict, *, client: bool = False) -> dict:
    from disputes import blocks
    from disputes import corrections as co
    from disputes.web.pii import mask_account
    row = {"block_id": b["block_id"], "account": mask_account(b["account_number"]),
           "bureaus": ", ".join(co.cra_display(c) for c in b["cras"]), "what": blocks.scope_words(b).capitalize(),
           "since": _day(b["received_date"]) + f" {b['received_date'].year}", "status": b["status"],
           "released": (_day(b["released_at"]) + f" {b['released_at'].year}") if b.get("released_at") else None}
    if not client:
        row.update({"source": blocks.SOURCE_LABELS[b["source"]], "reference": b["reference"],
                    "by": b["recorded_by"], "case_id": b["case_id"], "related": b.get("related_cases", 0),
                    "release_reason": b.get("release_reason"), "released_by": b.get("released_by")})
    return row


def block_banner(conn, case: dict) -> list[dict]:
    """UX-62.1: one banner line per active block on the case's account."""
    from disputes import blocks
    return [{**block_row(b), "scope": b["scope"],
             "source_words": blocks.SOURCE_LABELS[b["source"]][0].lower() + blocks.SOURCE_LABELS[b["source"]][1:]}
            for b in blocks.active_for(conn, tenant_id=case["tenant_id"], account_number=case.get("account_number"))]


def block_form_view(conn, case: dict, role, handoff_open: bool, furnished=None) -> dict | None:
    """The 'Record an identity-theft block' form on an ID-fraud case (SUPERVISOR; after the handoff closes)."""
    from disputes import blocks
    from disputes.investigation import log as inv
    if role != Role.SUPERVISOR or handoff_open or not inv.is_fraud_case(case):
        return None
    from disputes import handoff     # design note: offered once the R-42 handoff is closed with "Continue"
    if not any(h["close_result"] == "CONTINUE" for h in handoff.history(conn, tenant_id=case["tenant_id"],
                                                                          case_id=case["case_id"])):
        return None
    if case["state"] in ("SUBMITTED_STUB",):
        return None
    return {"cras": list(blocks.known_cras()), "default_cras": furnished or list(blocks.known_cras()),
            "sources": [(k, blocks.SOURCE_LABELS[k]) for k in blocks.SOURCES],
            "fields": [(k, blocks.FIELD_LABELS[k]) for k in blocks.FIELDS], "counsel": blocks.COUNSEL_LINE}


def _is_fraud(case: dict) -> bool:
    from disputes.investigation import log as inv
    return inv.is_fraud_case(case)
