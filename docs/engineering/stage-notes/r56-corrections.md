# R-56 Correction propagation and correction tracker

Spec: `docs/product/roadmap-2026-12.md` §4 R-56 (AC-56.1 to 56.5). Design: `docs/ux/r56-r57-r59-design-notes.md` (UX-56.1 to 56.6). Synthetic only; nothing is sent.

## Built
- Migration 0050 `cra_corrections` and `disputes/corrections.py`. On final approval of MODIFY or DELETE (`actions._finalise`, both single and second approval), one row per CRA in `furnished_to` (from EV-FURNISHING, R-55; the sending CRA alone if there is no furnishing record): ACDV_RESPONSE for the sending CRA, AUD_STUB (`placeholder-aud-0.1`, R-47 banner, "NOT SENT") for the others, plus one SOR_UPDATE_INSTRUCTION (months, what changes, effective cycle, expected file date).
- Effective cycle = first reporting cycle after approval, using the SoR `cycle_day` when EV-ACCOUNT has it, otherwise month end ("expected").
- States GENERATED → CONFIRMED_NEXT_CYCLE / MISMATCH_NEXT_CYCLE (R-57 will drive these via `corrections.set_state`) and CANCELLED (reason ≥ 10 characters). Reopen (R-20, supervisor or admin) cancels the open corrections with the reopen reason; re-approval creates package v2 rows. Events: CORRECTION_GENERATED, CORRECTION_STATE_CHANGED.
- CRA labels: one mapping table `reference_tables/cra_labels.json` (verified=false, `real_cra_id` null) per the PM ruling; UI text comes from `corrections.cra_display`.
- UI: case-view Corrections panel after Claims plus the tally in the decision rail; AUD stub page `/ops/t/{t}/cases/{c}/corrections/{id}`; queue view `?view=corrections` ("Corrections not confirmed N"); client overview line "Corrections waiting for next cycle: N · older than one cycle: M" linking to `/client?corr=waiting|older`; client case list column; client case page table (no staff names, no stub links); export section "Corrections" (client copy too).
- Demo: scenario `corrected` (MODIFY approved, three bureaus); demo evidence carries EV-FURNISHING.

## Decisions (flag to PM/UX)
- "Older than one cycle" = unconfirmed and its expected next-cycle file date has passed. The portal counts are cases, not correction rows, so the filtered list's row count equals the figure (UX-56.5). They ignore the period selector, like Needs your action.
- "(sent the dispute)" after the sending CRA is the design's wording; it describes the bureau, not us.

## Tests
`src/tests/test_corrections.py` (11).
