"""R-10 outcome rules, R-29 explainability. OWNER: rules agent.

Precedence: any escalation condition > MODIFY > VERIFY. All triggered reasons are recorded
as RuleFirings (rule ID + version + evidence IDs). The system never proposes DELETE.
INVARIANT (B1, ≥10,000 property tests): VERIFIED_AS_REPORTED ⇒ every month MATCH ∧ every
category field MATCH ∧ no escalation ∧ every claim CONTRADICTED ∧ categories a non-empty subset
of {PAYMENT_HISTORY, ACCOUNT_STATUS, BALANCE}.

Rules 2.0.0 (batch 2, R-07 v2): a category set ⊆ {PAYMENT_HISTORY, ACCOUNT_STATUS, BALANCE} is
investigated in one case; MULTI_ISSUE only for other combinations. Month rules M1, M2, C1 apply
when PAYMENT_HISTORY is a category; C2, C3 and K1 apply to every investigated case; X records
each R-60/R-61 CategoryCheck (see _apply_category_checks). The rest of v1.0.0, in evaluation order, in evaluation order (all are evaluated; nothing short-circuits the record):
  U   upstream_escalations ∪ classification.escalations -> recorded as-is (force ESCALATED).
  S   scope guard (R-06/R-07): route ESCALATE_* -> its reason; categories with IDENTITY_FRAUD
      -> ID_FRAUD_SUSPECTED; >1 real category -> MULTI_ISSUE; UNCERTAIN or empty -> CLASS_CONFLICT;
      route inconsistent with categories (INVESTIGATE without exactly {PAYMENT_HISTORY}, or
      OUT_OF_SCOPE with exactly {PAYMENT_HISTORY}) -> CLASS_CONFLICT (fail safe).
      A single non-PH category routed OUT_OF_SCOPE with no escalation -> OUT_OF_SCOPE.
  The month and note rules below run only when categories == {PAYMENT_HISTORY} (the only
  investigated category); otherwise the comparisons are recorded as notes, not reasons.
  M1  no comparisons -> MONTHS_UNDETERMINED (R-08).
  M2  any NO_DATA -> EVIDENCE_MISSING.
  C1  cycle evidence with several SoR rows for a disputed month -> EVIDENCE_CONFLICT.
  C2  HARDSHIP/DEFERRAL/FORBEARANCE note overlapping a disputed month -> EVIDENCE_CONFLICT.
      Overlap: closed date interval [start_date, end_date] intersects the disputed calendar
      month [first day, last day]. Missing end_date = open-ended. Missing/unparseable
      start_date or end_date, or an unknown note type -> treated as overlapping (fail safe).
  C3  llm_note_flag -> EVIDENCE_CONFLICT (a free-text note can only add an escalation).
  K1  when otherwise VERIFY (no reason so far and no MISMATCH): any claim not validly
      CONTRADICTED -> CLAIM_UNRESOLVED. "Validly" = finding CONTRADICTED and ≥1 evidence ID that
      exists in the evidence list; finding None counts as unresolved.
  G-b2 when otherwise VERIFY (evaluated before K1 fires; PM ruling 2026-12-08, product policy): a
      consumer-authored letter attachment (rules.evidence.is_consumer_letter) says a document is enclosed or
      attached (rules.evidence.enclosure_references) and the ACDV carries no non-letter attachment
      -> CLAIM_UNRESOLVED ("consumer refers to a document we did not receive"). Recorded with K1's firing when
      both apply; a NOTE when the case is already escalated or MODIFY. Only ever adds an escalation.
  G-b2.NO_CLAIMS any consumer-authored letter with no claim sourced from it -> CLAIM_UNRESOLVED ("we could not
      identify what the consumer contests, so a person reads it") when otherwise VERIFY or already
      CLAIM_UNRESOLVED; a NOTE otherwise. Only ever adds an escalation.
  N   (rules 2.1.0, PM ruling 2026-12-11) R-54.NOTHING_FOUND: an investigated case whose investigation log has a
      NOT_FOUND result for an evidence-critical required step (checklist flag `nothing_found_blocks_verify`) ->
      EVIDENCE_MISSING, the detail naming the step in plain words. Steps whose NOT_FOUND is routine
      (`nothing_found_is_normal`: notes, prior disputes, block registry) stay neutral. Only ever adds an escalation.
  N2  (PM ruling 2026-12-11 (b)) an evidence-critical required step at NOT_APPLICABLE (the pipeline logs LEDGER_WINDOW
      and PAYMENT_PROFILE so when no disputed month was identified) -> EVIDENCE_MISSING when nothing else escalated
      (M1 MONTHS_UNDETERMINED normally has). A required step at NOT_APPLICABLE never lets a case verify.
  O   reasons -> ESCALATED (no corrections); else any MISMATCH -> MODIFY with one Correction per
      mismatched month; else VERIFIED_AS_REPORTED. DELETE is never produced.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date

from disputes import reference
from disputes.domain import (Category, Claim, ClaimFinding, Classification, Correction, Decision,
                             EscalationReason, Evidence, MonthComparison, MonthResult, NoteType,
                             Outcome, Route, RuleFiring)
from disputes.rules.categories import INVESTIGABLE, CategoryCheck, is_investigable
from disputes.rules.compare import RATING_TABLE
from disputes.rules.evidence import (GB2_NO_CLAIMS_RULE_ID, GB2_NO_CLAIMS_TEXT, GB2_RULE_ID, GB2_TEXT,
                                     enclosure_references, is_consumer_letter, valid_month)

RULES_VERSION = "2.1.0"

CONFLICT_NOTE_TYPES = frozenset({NoteType.HARDSHIP, NoteType.DEFERRAL, NoteType.FORBEARANCE})
PH_ONLY = frozenset({Category.PAYMENT_HISTORY})
_REASON_ORDER = {r: i for i, r in enumerate(EscalationReason)}

# Requirement that raises each reason upstream (for R-29 rule IDs of upstream escalations).
UPSTREAM_ORIGIN = {
    EscalationReason.INTAKE_INVALID: "R-02", EscalationReason.DOC_UNREADABLE: "R-03",
    EscalationReason.BREACHED: "R-05", EscalationReason.CLASS_CONFLICT: "R-07",
    EscalationReason.ID_FRAUD_SUSPECTED: "R-07", EscalationReason.MULTI_ISSUE: "R-07",
    EscalationReason.MONTHS_UNDETERMINED: "R-08", EscalationReason.EVIDENCE_MISSING: "R-10",
    EscalationReason.EVIDENCE_CONFLICT: "R-10", EscalationReason.CLAIM_UNRESOLVED: "R-10",
    EscalationReason.QUOTE_UNLOCATED: "R-11", EscalationReason.UNADDRESSED_CLAIM: "R-11",
    EscalationReason.DRAFT_INVALID: "R-13", EscalationReason.LLM_UNAVAILABLE: "R-15",
    EscalationReason.SYSTEM_ERROR: "R-15", EscalationReason.BLOCKED_ACCOUNT: "R-62",
}
NOTHING_FOUND_RULE_ID = "R-54.NOTHING_FOUND"   # recorded as R-54.NOTHING_FOUND.<STEP_TYPE>
NOT_APPLICABLE_RULE_ID = "R-54.NOT_APPLICABLE"   # rule N2, recorded as R-54.NOT_APPLICABLE.<STEP_TYPE>
CHECKLIST_TABLE = "investigation_checklist"
# Required steps that carry neither checklist flag, with why (PM ruling 2026-12-11; the property test checks every
# required step is flagged or listed here). ACDV_FIELDS / ATTACHMENT / DATES_CHECK never log NOT_FOUND (they log
# UNAVAILABLE or NOT_APPLICABLE, which the R-54 checklist and other rules already handle); CLAIM_EXTRACTION's
# "no claims" is covered by the no-claims guard and G-b2.NO_CLAIMS; RED_FLAGS / ACCOUNT_OPENING (identity match)
# are deferred by the ruling and every IDENTITY_FRAUD case is escalated anyway.
NOTHING_FOUND_EXCLUDED = frozenset({"ACDV_FIELDS", "ATTACHMENT", "DATES_CHECK", "CLAIM_EXTRACTION", "RED_FLAGS",
                                    "ACCOUNT_OPENING"})


def evidence_critical_steps(categories) -> dict[str, str]:
    """{step_type: plain words} of the evidence-critical required steps for the categories (the investigation log's
    plain label, as the reviewer sees it in the log; the checklist label when there is none)."""
    from disputes.investigation.log import PLAIN_LABELS
    cats = {str(c) for c in categories or ()}
    out: dict[str, str] = {}
    for e in reference.load(CHECKLIST_TABLE)["entries"]:
        if e["category"] in cats and e.get("nothing_found_blocks_verify") and not e.get("nothing_found_is_normal"):
            out.setdefault(e["step_type"], PLAIN_LABELS.get(e["step_type"]) or e["label"])
    return out


def nothing_found_detail(words: str) -> str:
    """Plain sentence for the Decision panel (fits the panel's plain-text check; no codes)."""
    # UX review PR #59 small item 5: read after "Triggered by:", so it starts lower case
    return (f"no record found for a required check ({words.lower()}). "
            "Someone must find it before the case can be verified")


ROUTE_REASON = {
    Route.ESCALATE_FRAUD: EscalationReason.ID_FRAUD_SUSPECTED,
    Route.ESCALATE_MULTI_ISSUE: EscalationReason.MULTI_ISSUE,
    Route.ESCALATE_CLASS_CONFLICT: EscalationReason.CLASS_CONFLICT,
}


def _month_bounds(m: str) -> tuple[date, date]:
    y, mo = int(m[:4]), int(m[5:7])
    return date(y, mo, 1), date(y, mo, monthrange(y, mo)[1])


def _parse_date(v) -> date | None:
    if not isinstance(v, str):
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def note_overlaps(note: dict, month: str) -> tuple[bool, str]:
    """(overlaps, why). Closed-interval overlap of the note with the calendar month; fail safe
    (True) when the note's dates cannot be read. `month` must be YYYY-MM."""
    s, e = _month_bounds(month)
    start = _parse_date(note.get("start_date"))
    if start is None:
        return True, "note start_date missing or unparseable (fail safe)"
    end_raw = note.get("end_date")
    if end_raw is None:
        return start <= e, "open-ended note (no end_date)"
    end = _parse_date(end_raw)
    if end is None:
        return True, "note end_date unparseable (fail safe)"
    if end < start:
        return True, "note end_date before start_date (fail safe)"
    return start <= e and end >= s, f"{start.isoformat()}..{end.isoformat()} vs {month}"


def note_is_conflict_type(note: dict) -> tuple[bool, str]:
    t = note.get("type")
    if t not in {x.value for x in NoteType}:
        return True, f"unknown note type {t!r} (fail safe)"
    return NoteType(t) in CONFLICT_NOTE_TYPES, str(t)


class _Acc:
    def __init__(self, known: set[str]):
        self.known = known
        self.reasons: list[EscalationReason] = []
        self.firings: list[RuleFiring] = []

    def escalate(self, reason: EscalationReason, rule_id: str, evidence_ids=(), detail: str = ""):
        if reason not in self.reasons:
            self.reasons.append(reason)
        self.fire(rule_id, reason.value, evidence_ids, detail)

    def fire(self, rule_id: str, result: str, evidence_ids=(), detail: str = ""):
        ids = tuple(dict.fromkeys(i for i in evidence_ids if i in self.known))  # cite only real evidence
        self.firings.append(RuleFiring(rule_id, RULES_VERSION, result, ids, detail))


def claim_is_valid_contradiction(c: Claim, known_ids: set[str]) -> bool:
    return (c.finding == ClaimFinding.CONTRADICTED and bool(c.evidence_ids)
            and all(i in known_ids for i in c.evidence_ids))


def decide(*, classification: Classification, comparisons: list[MonthComparison], evidence: list[Evidence],
           claims: list[Claim], upstream_escalations: tuple[EscalationReason, ...] = (),
           llm_note_flag: bool = False, category_checks: tuple[CategoryCheck, ...] = (),
           investigation_steps: tuple[tuple[str, str], ...] = ()) -> Decision:
    """Inputs are everything known about the case so far; `upstream_escalations` carries
    reasons raised by intake / classification / claims / drafting (they force ESCALATED).
    - any NO_DATA -> EVIDENCE_MISSING
    - HARDSHIP/DEFERRAL/FORBEARANCE note overlapping a disputed month, or llm_note_flag -> EVIDENCE_CONFLICT
    - any claim SUPPORTED or NOT_ADDRESSABLE (when otherwise VERIFY) -> CLAIM_UNRESOLVED
    - any MISMATCH and no escalation -> MODIFY with a Correction per mismatched month
    - else VERIFIED_AS_REPORTED
    - `investigation_steps`: (step_type, result) pairs from the R-54 log; a NOT_FOUND on an evidence-critical
      required step -> EVIDENCE_MISSING (R-54.NOTHING_FOUND)
    See the module docstring for the exact rule list.
    """
    by_id = {e.evidence_id: e for e in evidence}
    known = set(by_id)
    acc = _Acc(known)
    acdv = ("EV-ACDV",) if "EV-ACDV" in known else ()
    att_ids = tuple(i for i in sorted(known) if i.startswith("EV-ATT-"))

    # U: upstream reasons
    for r in tuple(upstream_escalations) + tuple(classification.escalations):
        r = EscalationReason(r)
        if r in acc.reasons:
            continue
        cite = acdv + (att_ids if r == EscalationReason.DOC_UNREADABLE else ())
        acc.escalate(r, f"{UPSTREAM_ORIGIN[r]}.{r.value}", cite, "raised upstream; recorded by R-10")

    # S: scope guard
    cats = frozenset(Category(c) for c in classification.categories)
    route = Route(classification.route)
    if route in ROUTE_REASON:
        acc.escalate(ROUTE_REASON[route], f"R-07.ROUTE.{route.value}", acdv, f"route {route.value}")
    real = cats - {Category.UNCERTAIN}
    if Category.IDENTITY_FRAUD in cats:
        acc.escalate(EscalationReason.ID_FRAUD_SUSPECTED, "R-10.SCOPE.ID_FRAUD", acdv, "IDENTITY_FRAUD in categories")
    investigable = is_investigable(cats)   # R-07 v2: non-empty ⊆ {PAYMENT_HISTORY, ACCOUNT_STATUS, BALANCE}
    if len(real) > 1 and not investigable:
        acc.escalate(EscalationReason.MULTI_ISSUE, "R-10.SCOPE.MULTI_ISSUE", acdv,
                     "categories " + ",".join(sorted(real)))
    if not real or Category.UNCERTAIN in cats:
        acc.escalate(EscalationReason.CLASS_CONFLICT, "R-10.SCOPE.UNCERTAIN", acdv, "category undetermined")
    if (route == Route.INVESTIGATE) != investigable:
        acc.escalate(EscalationReason.CLASS_CONFLICT, "R-10.SCOPE.ROUTE_INCONSISTENT", acdv,
                     f"route {route.value} inconsistent with categories {sorted(cats)}")

    in_scope = investigable
    ph = in_scope and Category.PAYMENT_HISTORY in cats
    mismatches = [c for c in comparisons if c.result == MonthResult.MISMATCH] if ph else []
    cat_corrections: list[Correction] = []

    if in_scope:
        months = sorted({c.month for c in comparisons})
        # M1 (payment history only; other categories report missing months as NO_DATA rows)
        if ph and not comparisons:
            acc.escalate(EscalationReason.MONTHS_UNDETERMINED, "R-08.MONTHS_UNDETERMINED", acdv,
                         "no disputed month in the ACDV or the claims")
        # M2
        nodata = [c for c in comparisons if c.result == MonthResult.NO_DATA] if ph else []
        if nodata:
            acc.escalate(EscalationReason.EVIDENCE_MISSING, "R-10.EVIDENCE_MISSING",
                         [i for c in nodata for i in c.evidence_ids] or acdv,
                         "NO_DATA for " + ",".join(c.month for c in nodata))
        # C1
        for m in (months if ph else []):
            ev = by_id.get(f"EV-CYCLE-{m}")
            if ev is not None and "conflicting_rows" in ev.content:
                acc.escalate(EscalationReason.EVIDENCE_CONFLICT, "R-10.EVIDENCE_CONFLICT.CYCLE_ROWS",
                             (ev.evidence_id,), f"{len(ev.content['conflicting_rows'])} SoR cycle rows for {m}")
        # C2
        valid_months = [m for m in months if valid_month(m)]
        for ev in sorted((e for e in evidence if e.kind == "note"), key=lambda e: e.evidence_id):
            is_type, why_type = note_is_conflict_type(ev.content)
            if not is_type:
                continue
            for m in valid_months:
                hit, why = note_overlaps(ev.content, m)
                if hit:
                    acc.escalate(EscalationReason.EVIDENCE_CONFLICT, "R-10.EVIDENCE_CONFLICT.NOTE",
                                 (ev.evidence_id,) + ((f"EV-CYCLE-{m}",) if f"EV-CYCLE-{m}" in known else ()),
                                 f"{why_type} note overlaps disputed month {m}: {why}")
        # C3
        if llm_note_flag:
            acc.escalate(EscalationReason.EVIDENCE_CONFLICT, "R-10.EVIDENCE_CONFLICT.LLM_NOTE_FLAG",
                         [e.evidence_id for e in evidence if e.kind == "free_text_note"] or acdv,
                         "LLM flagged a free-text note as conflicting")
        # X: R-60 / R-61 category checks (contract: rules.categories). Fail safe on a malformed check.
        cat_corrections = _apply_category_checks(acc, cats, category_checks, acdv)
        # N: R-54.NOTHING_FOUND (rules 2.1.0, PM ruling 2026-12-11)
        critical = evidence_critical_steps(cats)
        empty = list(dict.fromkeys(str(t) for t, r in investigation_steps if str(r) == "NOT_FOUND" and str(t) in critical))
        for t in empty:
            acc.escalate(EscalationReason.EVIDENCE_MISSING, f"{NOTHING_FOUND_RULE_ID}.{t}", acdv,
                         nothing_found_detail(critical[t]))
        # N2 (PM ruling 2026-12-11 (b)): an evidence-critical required step at NOT_APPLICABLE never lets the case
        # verify or modify. Today the only source is "no disputed month identified", which M1 already escalates
        # (MONTHS_UNDETERMINED), so N2 fires only if nothing else escalated (defence in depth, fail safe).
        na = list(dict.fromkeys(str(t) for t, r in investigation_steps
                                if str(r) == "NOT_APPLICABLE" and str(t) in critical))
        if na and not acc.reasons:
            for t in na:
                acc.escalate(EscalationReason.EVIDENCE_MISSING, f"{NOT_APPLICABLE_RULE_ID}.{t}", acdv,
                             f"a required check was marked not applicable ({critical[t].lower()}). "
                             "Someone must review it before the case can be verified")
        would_verify = not acc.reasons and not mismatches and not cat_corrections
        # K1
        unresolved = [c for c in claims if not claim_is_valid_contradiction(c, known)]
        if unresolved and not acc.reasons and not mismatches and not cat_corrections:
            acc.escalate(EscalationReason.CLAIM_UNRESOLVED, "R-10.CLAIM_UNRESOLVED",
                         [i for c in unresolved for i in c.evidence_ids if i in known] or acdv,
                         "; ".join(f"{c.claim_id}={c.finding.value if c.finding else 'NONE'}" for c in unresolved))
        elif unresolved:
            acc.fire("R-10.CLAIM_NOT_CONTRADICTED", "NOTE",
                     [i for c in unresolved for i in c.evidence_ids if i in known],
                     "not escalated as CLAIM_UNRESOLVED because the case is already escalated or MODIFY: "
                     + "; ".join(f"{c.claim_id}={c.finding.value if c.finding else 'NONE'}" for c in unresolved))
        # G-b2 (PM ruling 2026-12-08, product policy): every consumer-authored letter attachment is checked.
        # A referenced enclosure counts as received only when a non-letter attachment is present.
        atts = [e for e in evidence if e.kind == "attachment" and isinstance(e.content, dict)]
        aid = lambda e: str(e.content.get("attachment_id") or e.evidence_id[len("EV-ATT-"):])   # noqa: E731
        sources = {str(c.source_id) for c in claims}
        letters = [e for e in atts if aid(e) in sources or is_consumer_letter(e.content.get("extracted_text"))]
        received = len(letters) < len(atts)
        refs = [] if received else enclosure_references((aid(e), e.content.get("extracted_text")) for e in letters)
        if refs:
            cite = tuple(dict.fromkeys(f"EV-ATT-{r['attachment_id']}" for r in refs if f"EV-ATT-{r['attachment_id']}" in known))
            words = (f"{GB2_TEXT}: '{refs[0]['excerpt']}' (letter {refs[0]['attachment_id']}; "
                     "no other document was attached)")
            if would_verify:
                acc.escalate(EscalationReason.CLAIM_UNRESOLVED, GB2_RULE_ID, cite or acdv, words)
            else:
                acc.fire(GB2_RULE_ID, "NOTE", cite or acdv, words + "; not escalated by G-b2 because the case is "
                         "already escalated or MODIFY")
        # G-b2.NO_CLAIMS: a consumer-authored letter we identified no claim in. Escalates when the case would
        # otherwise verify, or is already CLAIM_UNRESOLVED (so the plain reason is on record); else a NOTE.
        silent = [e for e in letters if aid(e) not in sources]
        if silent:
            words = GB2_NO_CLAIMS_TEXT + " (letter " + ", ".join(aid(e) for e in silent) + ")"
            cite = tuple(e.evidence_id for e in silent)
            if would_verify or EscalationReason.CLAIM_UNRESOLVED in acc.reasons:
                acc.escalate(EscalationReason.CLAIM_UNRESOLVED, GB2_NO_CLAIMS_RULE_ID, cite, words)
            else:
                acc.fire(GB2_NO_CLAIMS_RULE_ID, "NOTE", cite, words + "; not escalated by G-b2 because the case "
                         "is already escalated or MODIFY")
    if comparisons and not ph:
        acc.fire("R-10.SCOPE.NOT_INVESTIGATED", "NOTE", [i for c in comparisons for i in c.evidence_ids],
                 "month comparisons present but PAYMENT_HISTORY is not an investigated category; not evaluated")

    reasons = tuple(sorted(acc.reasons, key=_REASON_ORDER.__getitem__))
    corrections: tuple[Correction, ...] = ()
    if reasons:
        outcome = Outcome.ESCALATED
        if ph:
            for c in mismatches:   # "mismatch shown, no outcome proposed" (PRD §6 acceptance)
                acc.fire("R-09.MISMATCH", "NOTE", c.evidence_ids,
                         f"{c.month}: reported {c.reported_rating}, expected {c.expected_rating} (not proposed: escalated)")
        acc.fire("R-10.OUTCOME", outcome.value, [i for f in acc.firings for i in f.evidence_ids],
                 "precedence: escalation > MODIFY > VERIFY; reasons " + ",".join(r.value for r in reasons))
    elif not in_scope:
        outcome = Outcome.OUT_OF_SCOPE
        acc.fire("R-10.OUTCOME", outcome.value, acdv, f"categories {sorted(cats)} routed OUT_OF_SCOPE")
    elif mismatches or cat_corrections:
        outcome = Outcome.MODIFY   # one MODIFY carries every corrected field, all categories
        corrections = tuple(Correction(c.month, "payment_rating", c.reported_rating, c.expected_rating)
                            for c in sorted(mismatches, key=lambda c: c.month)) + tuple(cat_corrections)
        acc.fire("R-10.OUTCOME", outcome.value,
                 [i for c in mismatches for i in c.evidence_ids]
                 + [i for k in category_checks if k.category in cats for r in k.rows for i in r.evidence_ids],
                 "; ".join(f"{x.month} {x.field}: {x.reported} -> {x.corrected}" for x in corrections))
    else:
        outcome = Outcome.VERIFIED_AS_REPORTED
        acc.fire("R-10.OUTCOME", outcome.value,
                 [i for c in comparisons for i in c.evidence_ids] + [i for c in claims for i in c.evidence_ids],
                 f"all {len(comparisons)} month(s) and {sum(len(k.rows) for k in category_checks)} field(s) "
                 f"MATCH, {len(claims)} claim(s) CONTRADICTED, no escalation")

    if outcome == Outcome.DELETE:  # R-10: never proposed by the system (unreachable; kept under -O)
        raise RuntimeError("R-10 violation: system proposed DELETE")
    return Decision(outcome=outcome, escalation_reasons=reasons, corrections=corrections,
                    firings=tuple(acc.firings), rules_version=RULES_VERSION,
                    table_versions=reference.versions(*_tables(cats)))


def _tables(cats) -> tuple[str, ...]:
    return ((RATING_TABLE,) + (("account_status_map",) if Category.ACCOUNT_STATUS in cats else ())
            + ((CHECKLIST_TABLE,) if is_investigable(cats) else ()))


def _apply_category_checks(acc: "_Acc", cats, checks, acdv) -> list[Correction]:
    """Record each investigated category's findings; return its corrections. Fail safe:
    a category with no check -> EVIDENCE_MISSING; a NO_DATA row without EVIDENCE_MISSING, or a
    MISMATCH row with neither a correction nor an escalation -> escalated here; a correction of
    DOFD is never proposed (R-60 rule 3)."""
    out: list[Correction] = []
    by_cat = {}
    for k in checks:
        by_cat.setdefault(Category(k.category), []).append(k)
    for cat in sorted(c for c in cats if c in INVESTIGABLE and c != Category.PAYMENT_HISTORY):
        ks = by_cat.get(cat, [])
        if len(ks) != 1:
            acc.escalate(EscalationReason.EVIDENCE_MISSING if not ks else EscalationReason.EVIDENCE_CONFLICT,
                         "R-10.CATEGORY_NOT_CHECKED", acdv, f"{cat}: {len(ks)} checks (expected 1)")
            continue
        k = ks[0]
        for f in k.escalations:
            acc.escalate(EscalationReason(f.reason), f.rule_id, f.evidence_ids, f.detail)
        reasons = {EscalationReason(f.reason) for f in k.escalations}
        nodata = [r for r in k.rows if r.result == MonthResult.NO_DATA]
        if nodata and EscalationReason.EVIDENCE_MISSING not in reasons:
            acc.escalate(EscalationReason.EVIDENCE_MISSING, f"R-10.{cat}.NO_DATA",
                         [i for r in nodata for i in r.evidence_ids] or acdv,
                         ", ".join(f"{r.field}@{r.cycle_month}" for r in nodata))
        fixed = {(c.month, c.field) for c in k.corrections}
        bad = [c for c in k.corrections if c.field == "dofd"]
        if bad:
            acc.escalate(EscalationReason.EVIDENCE_CONFLICT, "R-10.DOFD_NEVER_MODIFIED", acdv,
                         "a DOFD correction was proposed and refused")
        loose = [r for r in k.rows if r.result == MonthResult.MISMATCH and (r.cycle_month, r.field) not in fixed]
        if loose and not k.escalations:
            acc.escalate(EscalationReason.EVIDENCE_CONFLICT, f"R-10.{cat}.UNCORRECTED",
                         [i for r in loose for i in r.evidence_ids] or acdv,
                         ", ".join(f"{r.field}@{r.cycle_month}" for r in loose))
        out.extend(c for c in k.corrections if c.field != "dofd")
    for cat, ks in by_cat.items():
        if cat not in cats:
            acc.fire("R-10.SCOPE.NOT_INVESTIGATED", "NOTE", [i for k in ks for r in k.rows for i in r.evidence_ids],
                     f"{cat} check present but {cat} is not an investigated category; not evaluated")
    return out
