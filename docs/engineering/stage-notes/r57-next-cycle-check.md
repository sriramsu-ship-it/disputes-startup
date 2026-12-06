# R-57 Next-cycle consistency check

Spec: `docs/product/roadmap-2026-12.md` §4 R-57 (AC-57.1 to 57.4) and the PM rulings on alert actions. Design: `docs/ux/r56-r57-r59-design-notes.md` (UX-57.1 to 57.6). Synthetic only.

## Built
- **Generator** `synthgen/nextcycle.py`. From the tenant's open CRA corrections, it writes a next-cycle furnishing file (JSON lines, header `placeholder-cycle-0.1`, `synthetic: true`). Each row is one (CRA, account) with the values furnished per month. A seeded share (`--rate`, default 10%) regresses: a MODIFY value reverts, or a DELETEd account reappears. The injected IDs are returned separately and never written to the file.
  - Command: `python -m synthgen.cli next-cycle --tenant T --cycle YYYY-MM --file-date YYYY-MM-DD --out F [--seed --rate]`.
- **Check** `disputes/cycle.py`, run as `python -m disputes.cli check-cycle --tenant T --file F`. With `--enqueue` it becomes a `check_cycle` worker job.
  - Corrections compared: open CRA corrections whose effective cycle is on or before the file's cycle.
  - Match: the correction becomes CONFIRMED_NEXT_CYCLE, and any open alert closes.
  - Mismatch (REVERTED, MISSING or REAPPEARED): the correction becomes MISMATCH_NEXT_CYCLE, with one open alert per correction.
  - The SoR instruction follows its CRA rows.
  - Audit: one CYCLE_CHECKED event per case, carrying the file hash.
  - Re-running the same file (same tenant and hash) writes one CYCLE_RECHECKED event and marks the alerts re-checked. Nothing else changes.
  - Accounts with no correction are never alerted.
- **Tables** (migration 0060): `cycle_checks`, `reporting_alerts` (at most one open alert per correction), and `reporting_alert_notes`.
- **UI:**
  - Alert rows in the supervisor/admin queue, placed after the ID-fraud and BREACHED rows, with a red edge. Text reads "Re-reporting: Feb 2026 back to 60 days late" and "Expected …, found …".
  - A "Re-reporting alerts N" tab.
  - A case banner with the file date, short hash, bureau, and expected vs found values. It has Acknowledge and Raise with client actions (≥ 10 characters, audited, neither closes the alert), plus "Re-checked <day>, unchanged". When the alert closes, a green "Correction held … Alert closed."
  - Portal: raised alerts appear in Needs your action until a later check closes them, and "Corrections that did not hold next cycle: N" (own tenant).
- **PM follow-up from #35:** when there is no furnishing record, only the sending CRA is corrected, and the case shows "Other bureaus unknown: furnishing record missing" on the panel, the SoR row and the export, with a CORRECTION_FURNISHING_UNKNOWN audit event.

## Notes
- `check_cycle` runs in one transaction. A caller that already holds an open transaction must commit, because the audit chain's advisory lock is held until then.
- The demo seed does not create alerts. To show one, approve a MODIFY case, then run `next-cycle` with `--rate 1` and `check-cycle`.

## Tests
`src/tests/test_next_cycle.py` (10).
