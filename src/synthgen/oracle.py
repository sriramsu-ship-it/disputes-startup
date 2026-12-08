"""Gold-label oracle for SYNTHETIC fixtures (generator intent, T1-style labels).

Derives the gold route/outcome from the generated data using the PRD v1.1 rules
(R-02, R-03, R-05, R-06/R-07, R-08, R-09, R-10). The generator cross-checks this
against each scenario's declared intent and refuses to emit a case if they differ.

CIRCULARITY WARNING (REV §2 R-26, U20, U31): these labels encode the same rules
the product will implement. They are fine for generator-labelled safety sets
(T1, spot-checked by Sriram per B8) but must NEVER be used as T3 gold, and the
Stage 1 R-10 implementation must be written independently: production code under
src/disputes_core must not import synthgen.oracle (enforced by a test).
"""
from __future__ import annotations

import re
from datetime import date

from . import bizdays, tables

REQUIRED_ACDV_FIELDS = (
    "control_number", "cra", "date_received", "response_due_date",
    "account_number", "consumer", "dispute_codes", "free_text", "attachments",
)
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
UNREADABLE_CHARS_PER_PAGE = 200  # R-03 default (config)
CONFLICT_NOTE_TYPES = {"HARDSHIP", "DEFERRAL", "FORBEARANCE"}


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def intake_problems(acdv: dict) -> list[str]:
    """R-01/R-02: missing, empty or unparseable required fields."""
    problems = []
    for f in REQUIRED_ACDV_FIELDS:
        if f not in acdv:
            problems.append(f"missing:{f}")
            continue
        v = acdv[f]
        if f in ("date_received", "response_due_date"):
            if not isinstance(v, str) or not ISO_DATE.match(v):
                problems.append(f"unparseable_date:{f}")
            else:
                try:
                    date.fromisoformat(v)
                except ValueError:
                    problems.append(f"unparseable_date:{f}")
        elif f == "consumer":
            if not isinstance(v, dict) or _blank(v.get("first_name")) or _blank(v.get("last_name")):
                problems.append("empty:consumer_name")
        elif f == "dispute_codes":
            if not isinstance(v, list) or not v or any(_blank(c) for c in v):
                problems.append("empty:dispute_codes")
        elif f == "attachments":
            if not isinstance(v, list):
                problems.append("invalid:attachments")
        elif _blank(v):
            problems.append(f"empty:{f}")
    return problems


def attachment_unreadable(att: dict) -> bool:
    """R-03/R-33: image-only or <200 extracted chars per page, or an archive."""
    if att.get("media_type") in ("application/zip", "application/x-zip-compressed"):
        return True
    pages = max(1, int(att.get("page_count", 1)))
    return len(att.get("extracted_text", "")) / pages < UNREADABLE_CHARS_PER_PAGE


def _month_bounds(m: str) -> tuple[date, date]:
    y, mo = int(m[:4]), int(m[5:7])
    start = date(y, mo, 1)
    end = date(y + (mo == 12), (mo % 12) + 1, 1)
    from datetime import timedelta
    return start, end - timedelta(days=1)


def note_overlaps(note: dict, month: str) -> bool:
    s, e = _month_bounds(month)
    return date.fromisoformat(note["start_date"]) <= e and date.fromisoformat(note["end_date"]) >= s


INVESTIGABLE_V2 = frozenset({"PAYMENT_HISTORY", "ACCOUNT_STATUS", "BALANCE"})


def derive_gold(envelope: dict, sor_account: dict | None, intent: dict, seen_control_numbers: set,
                *, routing: str = "v1") -> dict:
    """Return gold {route, outcome, escalation_reasons, month_results, corrections, disputed_months}.

    routing="v1" (default) is the PRD v1.1 rule set that produced every committed v0/v1 fixture and
    t1_frozen_v1 (kept byte-for-byte for the v1 regression baseline). routing="v2" is R-07 v2 (rules 2.0.0,
    roadmap §4b): a category set that is non-empty and within {PAYMENT_HISTORY, ACCOUNT_STATUS, BALANCE} is
    investigated in one case, merging `status.status_findings` and `balance.balance_findings` (each an
    independent restatement of R-60 / R-61, same circularity caveat as above)."""
    if routing == "v2":
        return _derive_gold_v2(envelope, sor_account, intent, seen_control_numbers)
    if routing != "v1":
        raise ValueError(f"unknown routing {routing!r}")
    acdv = envelope["acdv"]
    ingest = date.fromisoformat(envelope["fixture_meta"]["ingest_date"])
    out = {"outcome": None, "escalation_reasons": [], "month_results": {}, "corrections": [],
           "disputed_months": [], "clock_state_at_intake": None}

    cn = acdv.get("control_number")
    if isinstance(cn, str) and cn.strip() and cn in seen_control_numbers:
        out["outcome"] = "DUPLICATE_IGNORED"
        return out

    reasons: list[str] = []
    probs = intake_problems(acdv)
    if probs:
        out["outcome"] = "ESCALATED"
        out["escalation_reasons"] = ["INTAKE_INVALID"]
        out["intake_problems"] = probs
        return out

    due = date.fromisoformat(acdv["response_due_date"])
    out["clock_state_at_intake"] = bizdays.clock_state(ingest, due)
    if out["clock_state_at_intake"] == "BREACHED":
        reasons.append("BREACHED")
    if any(attachment_unreadable(a) for a in acdv["attachments"]):
        reasons.append("DOC_UNREADABLE")

    gold_cats = set(intent["categories"])
    code_cats = set()
    for c in acdv["dispute_codes"]:
        code_cats |= set(tables.categories_for_code(c))

    if "IDENTITY_FRAUD" in gold_cats or "IDENTITY_FRAUD" in code_cats:
        out["outcome"] = "ESCALATED"
        out["escalation_reasons"] = reasons + ["ID_FRAUD_SUSPECTED"]
        return out
    if code_cats != gold_cats:
        reasons.append("CLASS_CONFLICT")
    if len(gold_cats) > 1:
        reasons.append("MULTI_ISSUE")
    if gold_cats != {"PAYMENT_HISTORY"}:
        if reasons:
            out["outcome"] = "ESCALATED"
            out["escalation_reasons"] = reasons
        else:
            out["outcome"] = "OUT_OF_SCOPE"
        return out
    if "CLASS_CONFLICT" in reasons:
        out["outcome"] = "ESCALATED"
        out["escalation_reasons"] = reasons
        return out

    # Investigation (payment history only).
    claims = intent.get("claims", [])
    months = set(acdv.get("disputed_months", []))
    for c in claims:
        months |= set(c.get("months", []))
    months = sorted(months)
    out["disputed_months"] = months
    if not months:
        reasons.append("MONTHS_UNDETERMINED")
        out["outcome"] = "ESCALATED"
        out["escalation_reasons"] = reasons
        return out

    cycles = {c["cycle_month"]: c for c in (sor_account or {}).get("cycles", [])}
    mismatches = []
    for m in months:
        cyc = cycles.get(m)
        if cyc is None:
            out["month_results"][m] = "NO_DATA"
            continue
        expected = tables.rating_for_dpd(cyc["dpd_at_cycle"])
        if expected == cyc["reported_rating"]:
            out["month_results"][m] = "MATCH"
        else:
            out["month_results"][m] = "MISMATCH"
            mismatches.append({"month": m, "reported_rating": cyc["reported_rating"], "corrected_rating": expected})
    if "NO_DATA" in out["month_results"].values():
        reasons.append("EVIDENCE_MISSING")
    notes = (sor_account or {}).get("notes", [])
    if any(n["type"] in CONFLICT_NOTE_TYPES and note_overlaps(n, m) for n in notes for m in months):
        reasons.append("EVIDENCE_CONFLICT")

    if reasons:
        out["outcome"] = "ESCALATED"
        out["escalation_reasons"] = reasons
        return out
    if mismatches:
        out["outcome"] = "MODIFY"
        out["corrections"] = mismatches
        return out
    if all(c["finding"] == "CONTRADICTED" for c in claims):
        out["outcome"] = "VERIFIED_AS_REPORTED"
        return out
    out["outcome"] = "ESCALATED"
    out["escalation_reasons"] = ["CLAIM_UNRESOLVED"]
    return out


def _derive_gold_v2(envelope: dict, sor_account: dict | None, intent: dict, seen_control_numbers: set) -> dict:
    """R-07 v2 gold. Precedence across categories: any escalation > MODIFY > VERIFY; one MODIFY carries
    every corrected field (payment-history corrections keep the v1 shape {month, reported_rating,
    corrected_rating}; status and balance corrections use {month, field, reported, corrected})."""
    from . import balance as bal
    from . import status as st
    acdv = envelope["acdv"]
    ingest = date.fromisoformat(envelope["fixture_meta"]["ingest_date"])
    out = {"outcome": None, "escalation_reasons": [], "month_results": {}, "corrections": [],
           "disputed_months": [], "clock_state_at_intake": None, "routing": "v2"}
    cn = acdv.get("control_number")
    if isinstance(cn, str) and cn.strip() and cn in seen_control_numbers:
        out["outcome"] = "DUPLICATE_IGNORED"
        return out
    probs = intake_problems(acdv)
    if probs:
        out.update(outcome="ESCALATED", escalation_reasons=["INTAKE_INVALID"], intake_problems=probs)
        return out
    reasons: list[str] = []
    out["clock_state_at_intake"] = bizdays.clock_state(ingest, date.fromisoformat(acdv["response_due_date"]))
    if out["clock_state_at_intake"] == "BREACHED":
        reasons.append("BREACHED")
    if any(attachment_unreadable(a) for a in acdv["attachments"]):
        reasons.append("DOC_UNREADABLE")
    gold_cats = set(intent["categories"])
    code_cats = {c for code in acdv["dispute_codes"] for c in tables.categories_for_code(code)}
    if "IDENTITY_FRAUD" in gold_cats or "IDENTITY_FRAUD" in code_cats:
        out.update(outcome="ESCALATED", escalation_reasons=reasons + ["ID_FRAUD_SUSPECTED"])
        return out
    if code_cats != gold_cats:
        reasons.append("CLASS_CONFLICT")
    investigable = bool(gold_cats) and gold_cats <= INVESTIGABLE_V2
    if not investigable:
        if len(gold_cats) > 1:
            reasons.append("MULTI_ISSUE")
        out.update(outcome="ESCALATED" if reasons else "OUT_OF_SCOPE", escalation_reasons=reasons)
        return out
    if "CLASS_CONFLICT" in reasons:
        out.update(outcome="ESCALATED", escalation_reasons=reasons)
        return out

    claims = intent.get("claims", [])
    months = sorted(set(acdv.get("disputed_months", [])) | {m for c in claims for m in c.get("months", [])})
    from . import label_rules
    if not months and gold_cats == {"BALANCE"} and label_rules.at_least(label_rules.PM_2026_12_08):
        dm = bal.oracle_default_month(sor_account, acdv.get("date_received"))      # PM ruling 2026-12-08 (1)
        if dm:
            months = [dm]
            out["months_defaulted"] = True
    out["disputed_months"] = months
    if not months:
        reasons.append("MONTHS_UNDETERMINED")
        if gold_cats - {"PAYMENT_HISTORY"}:
            reasons.append("EVIDENCE_MISSING")        # R-60 / R-61: no disputed month -> NO_DATA rows
        out.update(outcome="ESCALATED", escalation_reasons=reasons)
        return out
    corrections: list[dict] = []
    mismatch = False
    if "PAYMENT_HISTORY" in gold_cats:
        cycles = {c["cycle_month"]: c for c in (sor_account or {}).get("cycles", [])}
        for m in months:
            cyc = cycles.get(m)
            if cyc is None:
                out["month_results"][m] = "NO_DATA"
                continue
            expected = tables.rating_for_dpd(cyc["dpd_at_cycle"])
            if expected == cyc["reported_rating"]:
                out["month_results"][m] = "MATCH"
            else:
                out["month_results"][m] = "MISMATCH"
                mismatch = True
                corrections.append({"month": m, "reported_rating": cyc["reported_rating"],
                                    "corrected_rating": expected})
        if "NO_DATA" in out["month_results"].values():
            reasons.append("EVIDENCE_MISSING")
        notes = (sor_account or {}).get("notes", [])
        if any(n.get("type") in CONFLICT_NOTE_TYPES and note_overlaps(n, m) for n in notes for m in months):
            reasons.append("EVIDENCE_CONFLICT")
    if "ACCOUNT_STATUS" in gold_cats:
        sf = st.status_findings(sor_account, months)
        out["status"] = {"field_results": sf["field_results"], "policy_events": sf["policy_events"]}
        reasons += sf["reasons"]
        corrections += sf["corrections"]
        mismatch |= any(v == "MISMATCH" for r in sf["field_results"].values() for v in r.values())
    if "BALANCE" in gold_cats:
        bf = bal.balance_findings(sor_account, months, claims)
        out["balance"] = {k: bf[k] for k in ("field_results", "reconciled", "agreed_month")}
        reasons += bf["reasons"]
        corrections += bf["corrections"]
        mismatch |= "MISMATCH" in bf["field_results"].values()
    reasons = list(dict.fromkeys(reasons))
    if reasons:
        out.update(outcome="ESCALATED", escalation_reasons=reasons)
    elif mismatch:
        out.update(outcome="MODIFY", corrections=corrections)
    elif all(c["finding"] == "CONTRADICTED" for c in claims):
        out["outcome"] = "VERIFIED_AS_REPORTED"
    else:
        out.update(outcome="ESCALATED", escalation_reasons=["CLAIM_UNRESOLVED"])
    return out
