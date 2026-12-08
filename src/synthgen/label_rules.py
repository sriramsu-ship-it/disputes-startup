"""Which revision of the gold-label rules the synthetic oracles apply. SYNTHETIC LABELS ONLY.

t1_frozen_v2 (committed 2026-12-08, generator 2.0.0) was labelled BEFORE the PM rulings of 2026-12-08 and the
PR #51 UX review. Frozen sets are never edited, so `evals freeze-t1` reproduces that set byte for byte with
`use(V2_FROZEN)`; everything else (fresh seeds, the stratum builders, the guided pack) uses `CURRENT`.

Revisions:
  "2.0.0"       as frozen in t1_frozen_v2.
  "2026-12-08"  PM ruling (1): a BALANCE-only case that names no month uses the latest SoR cycle on or before the
                ACDV date_received; PM ruling (3): the balance ledger reconciles as one running chain through every
                disputed cycle; UX item 3: a furnished date with no date in our record is NO_DATA (EVIDENCE_MISSING,
                no correction; a DOFD also stays EVIDENCE_CONFLICT).
The oracles stay independent of `disputes.rules` (U35 circularity caveat unchanged).
"""
from __future__ import annotations

from contextlib import contextmanager

V2_FROZEN = "2.0.0"
PM_2026_12_08 = "2026-12-08"
CURRENT = PM_2026_12_08
_ORDER = (V2_FROZEN, PM_2026_12_08)
_active = CURRENT


def active() -> str:
    return _active


def at_least(rev: str) -> bool:
    return _ORDER.index(_active) >= _ORDER.index(rev)


@contextmanager
def use(rev: str):
    """Temporarily label with an earlier revision (only `evals freeze-t1` for t1_frozen_v2 should need this)."""
    global _active
    if rev not in _ORDER:
        raise ValueError(f"unknown label rules revision {rev!r}")
    prev, _active = _active, rev
    try:
        yield
    finally:
        _active = prev
