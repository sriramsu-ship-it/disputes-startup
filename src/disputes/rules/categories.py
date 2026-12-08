"""Batch 2 shared contract (R-07 v2 multi-category investigation). OWNER: rules agent.

Every investigated category other than PAYMENT_HISTORY (R-60 ACCOUNT_STATUS, R-61 BALANCE) is
checked by a pure, deterministic function that returns a CategoryCheck. `outcome.decide`
combines them with the payment-history month rules under one precedence:
any escalation in any category > MODIFY > VERIFY. One MODIFY carries every corrected field.

A checker never decides the outcome itself. It reports:
- rows: one FieldComparison per compared field (MATCH / MISMATCH / NO_DATA), cited;
- escalations: CategoryFinding(reason, rule_id, evidence_ids, detail). decide() records each
  as a RuleFiring and forces ESCALATED. Any NO_DATA row must come with an EVIDENCE_MISSING
  finding (decide() also enforces this, fail safe);
- corrections: the Correction for each MISMATCH the checker would MODIFY (field names as in
  the furnishing record, e.g. "account_status", "current_balance"). A MISMATCH row without a
  correction (e.g. DOFD) must come with an escalation; decide() enforces this too;
- view: plain JSON-able data for the case view and export (tables, timeline points).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from disputes.domain import Category, Correction, EscalationReason, MonthResult

INVESTIGABLE = frozenset({Category.PAYMENT_HISTORY, Category.ACCOUNT_STATUS, Category.BALANCE})


@dataclass(frozen=True)
class FieldComparison:
    category: Category
    field: str                      # e.g. "account_status", "dofd", "current_balance"
    cycle_month: str                # the reported cycle the value belongs to (YYYY-MM)
    reported: str | None            # as furnished / reported (strings; cents as integers in text)
    record: str | None              # our system of record
    result: MonthResult
    evidence_ids: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class CategoryFinding:
    reason: EscalationReason
    rule_id: str                    # e.g. "R-60.DOFD_MISMATCH", "R-61.LEDGER_UNRECONCILED"
    evidence_ids: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class CategoryCheck:
    category: Category
    rows: tuple[FieldComparison, ...] = ()
    escalations: tuple[CategoryFinding, ...] = ()
    corrections: tuple[Correction, ...] = ()
    view: dict = field(default_factory=dict)

    @property
    def problem(self) -> bool:
        """UX-MC.2: a category with a Differs or No record result."""
        return any(r.result != MonthResult.MATCH for r in self.rows)


def is_investigable(categories) -> bool:
    """R-07 v2: a non-empty category set ⊆ {PAYMENT_HISTORY, ACCOUNT_STATUS, BALANCE}."""
    cats = frozenset(Category(c) for c in categories)
    return bool(cats) and cats <= INVESTIGABLE
