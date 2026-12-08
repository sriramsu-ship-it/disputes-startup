"""Batch 2 shared rules (R-07 v2 + outcome precedence across categories), property-tested.

B1-style: over ≥10,000 generated cases, VERIFY is impossible while any compared field in any
category is MISMATCH or NO_DATA; any escalation beats MODIFY; one MODIFY carries every corrected
field; DOFD is never corrected; DELETE is never proposed."""
from __future__ import annotations

import random
from dataclasses import replace
from datetime import datetime, timezone

from disputes.domain import (Category, Claim, ClaimFinding, Classification, Correction,
                             EscalationReason as ER, Evidence, MonthComparison, MonthResult, Outcome, Route)
from disputes.rules.categories import CategoryCheck, CategoryFinding, FieldComparison, is_investigable
from disputes.rules.outcome import decide

NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)
EV = [Evidence("EV-ACDV", "acdv", "acdv", NOW, "0" * 64, {}), Evidence("EV-CYCLE-2026-03", "cycle", "mock_sor", NOW, "0" * 64, {})]
FIELDS = {Category.ACCOUNT_STATUS: ("account_status", "date_opened", "dofd"),
          Category.BALANCE: ("current_balance", "amount_past_due")}


def cls(cats, route=Route.INVESTIGATE):
    c = frozenset(cats)
    return Classification(c, c, c, (), None, route)


def good_claim():
    return Claim("C1", "t", "q", "A1", (0, 1), "PAYMENT_EVENT", ("2026-03",), ClaimFinding.CONTRADICTED, ("EV-CYCLE-2026-03",))


def random_check(rng, cat) -> CategoryCheck:
    rows, corr, esc = [], [], []
    for f in FIELDS[cat]:
        res = rng.choices(list(MonthResult), weights=[6, 3, 1])[0]
        rows.append(FieldComparison(cat, f, "2026-03", "a", "b", res, ("EV-CYCLE-2026-03",)))
        if res == MonthResult.MISMATCH and rng.random() < 0.8:
            corr.append(Correction("2026-03", f, "a", "b"))      # includes a (refused) dofd correction sometimes
        if res == MonthResult.NO_DATA and rng.random() < 0.7:
            esc.append(CategoryFinding(ER.EVIDENCE_MISSING, "R-6x.EVIDENCE_MISSING"))
    if rng.random() < 0.15:
        esc.append(CategoryFinding(ER.EVIDENCE_CONFLICT, "R-6x.CONFLICT"))
    return CategoryCheck(cat, tuple(rows), tuple(esc), tuple(corr))


def test_verify_impossible_with_any_non_match_in_any_category():
    rng = random.Random(20261208)
    seen = {o: 0 for o in Outcome}
    for _ in range(10_000):
        cats = set(rng.sample([Category.PAYMENT_HISTORY, Category.ACCOUNT_STATUS, Category.BALANCE], rng.randint(1, 3)))
        ph_res = rng.choices(list(MonthResult), weights=[6, 3, 1])[0]
        comps = [MonthComparison("2026-03", 0, "PH_R0", "PH_R0" if ph_res == MonthResult.MATCH else "PH_R30",
                                 ph_res, ("EV-CYCLE-2026-03",))] if Category.PAYMENT_HISTORY in cats else []
        if ph_res == MonthResult.NO_DATA and comps:
            comps = [MonthComparison("2026-03", None, None, None, MonthResult.NO_DATA, ())]
        checks = tuple(random_check(rng, c) for c in sorted(cats) if c != Category.PAYMENT_HISTORY)
        if rng.random() < 0.03:
            checks = checks[1:]                                   # a missing check fails safe
        dec = decide(classification=cls(cats), comparisons=comps, evidence=EV, claims=[good_claim()],
                     category_checks=checks)
        seen[dec.outcome] += 1
        non_match = [r for k in checks for r in k.rows if r.result != MonthResult.MATCH] + \
                    [c for c in comps if c.result != MonthResult.MATCH]
        assert dec.outcome != Outcome.DELETE
        assert all(c.field != "dofd" for c in dec.corrections)
        if dec.outcome == Outcome.VERIFIED_AS_REPORTED:
            assert not non_match and len(checks) == len(cats - {Category.PAYMENT_HISTORY})
        if any(k.escalations for k in checks) or any(r.result == MonthResult.NO_DATA for r in non_match):
            assert dec.outcome == Outcome.ESCALATED
        if dec.outcome == Outcome.MODIFY:
            wanted = {(c.month, c.field) for k in checks for c in k.corrections}
            assert wanted <= {(c.month, c.field) for c in dec.corrections}
            assert not dec.escalation_reasons
        if dec.outcome == Outcome.ESCALATED:
            assert not dec.corrections
    assert min(seen[o] for o in (Outcome.VERIFIED_AS_REPORTED, Outcome.MODIFY, Outcome.ESCALATED)) > 100


def test_investigable_sets_and_multi_issue():
    assert is_investigable({Category.PAYMENT_HISTORY, Category.BALANCE, Category.ACCOUNT_STATUS})
    assert not is_investigable({Category.PAYMENT_HISTORY, Category.OTHER})
    assert not is_investigable(set())
    dec = decide(classification=cls({Category.PAYMENT_HISTORY, Category.OTHER}), comparisons=[],
                 evidence=EV, claims=[])
    assert ER.MULTI_ISSUE in dec.escalation_reasons
    dec = decide(classification=cls({Category.BALANCE, Category.IDENTITY_FRAUD}, Route.ESCALATE_FRAUD),
                 comparisons=[], evidence=EV, claims=[])
    assert ER.ID_FRAUD_SUSPECTED in dec.escalation_reasons


def test_one_modify_carries_every_category():
    st = CategoryCheck(Category.ACCOUNT_STATUS, (FieldComparison(Category.ACCOUNT_STATUS, "account_status", "2026-03",
                       "CURRENT", "PAID_IN_FULL", MonthResult.MISMATCH, ("EV-CYCLE-2026-03",)),),
                       (), (Correction("2026-03", "account_status", "CURRENT", "PAID_IN_FULL"),))
    bal = CategoryCheck(Category.BALANCE, (FieldComparison(Category.BALANCE, "current_balance", "2026-03", "500",
                        "0", MonthResult.MISMATCH, ("EV-CYCLE-2026-03",)),), (),
                        (Correction("2026-03", "current_balance", "500", "0"),))
    comps = [MonthComparison("2026-03", 0, "PH_R0", "PH_R30", MonthResult.MISMATCH, ("EV-CYCLE-2026-03",))]
    dec = decide(classification=cls(set(Category) & {Category.PAYMENT_HISTORY, Category.ACCOUNT_STATUS, Category.BALANCE}),
                 comparisons=comps, evidence=EV, claims=[good_claim()], category_checks=(st, bal))
    assert dec.outcome == Outcome.MODIFY
    assert {c.field for c in dec.corrections} == {"payment_rating", "account_status", "current_balance"}


def test_dofd_correction_is_refused_and_escalates():
    k = CategoryCheck(Category.ACCOUNT_STATUS, (FieldComparison(Category.ACCOUNT_STATUS, "dofd", "2026-03", "2025-01-01",
                      "2025-03-01", MonthResult.MISMATCH),), (), (Correction("2026-03", "dofd", "2025-01-01", "2025-03-01"),))
    dec = decide(classification=cls({Category.ACCOUNT_STATUS}), comparisons=[], evidence=EV, claims=[],
                 category_checks=(k,))
    assert dec.outcome == Outcome.ESCALATED and ER.EVIDENCE_CONFLICT in dec.escalation_reasons
    assert any(f.rule_id == "R-10.DOFD_NEVER_MODIFIED" for f in dec.firings)
