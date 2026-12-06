# Stage notes: R-54 investigation log (backend and export)

**Date:** 2026-12-06  **Owner:** developer  **Data:** synthetic only. **Spec:** `docs/product/roadmap-2026-12.md` R-54, AC-54.1 to AC-54.7.

## Bottom line
Every case now carries an ordered, insert-only log of what was checked, where, and what it showed. Approval is blocked while a required step for the case's category is missing, and a specialist or supervisor can clear the gap only by recording a manual check that names the missing step. The export shows the log right after the case summary. The /ops checklist UI is not in this change; it follows the UX note (`docs/ux/r54-investigation-log-design-note.md`).

## What was built
| Item | Where |
|---|---|
| `investigation_steps` table (insert-only triggers; `UNIQUE(case_id, seq)`; `covers_step_type` only on MANUAL_CHECK) | `src/disputes/db/migrations/0030_investigation_log.sql` |
| Required-steps checklist, R-35 format, `verified: false` | `src/disputes/reference_tables/investigation_checklist.json` |
| `record` (step plus INVESTIGATION_STEP audit event, own savepoint), `checklist`, `missing_required` | `src/disputes/investigation/log.py` |
| Pipeline logging: ACDV_FIELDS, ATTACHMENT (per attachment), SOR_ACCOUNT, LEDGER_WINDOW, PAYMENT_PROFILE, NOTES_STRUCTURED, NOTES_FREE_TEXT, CLAIM_EXTRACTION, CLAIM_MAPPING (per claim), RULE_EVALUATION, PRIOR_DISPUTES | `src/disputes/workflow/pipeline.py` |
| Approval blocker "Investigation step missing: ..." | `src/disputes/web/casedata.py` (`missing_steps`, `approval_blockers`) |
| Manual check action (SPECIALIST/SUPERVISOR; IN_REVIEW, ESCALATED, AWAITING_SECOND_APPROVAL; source, result, at least 10 characters, optional `covers_step_type`, known evidence IDs) | `src/disputes/web/actions.py` `add_manual_step`; `POST /ops/cases/{id}/actions/manual_step` |
| Checklist skip (`investigation_checklist_skip`) through the existing two-admin config flow | `src/disputes/config.py`, `web/configsvc.py` |
| Export section "Investigation steps" (staff names masked in the client copy) | `src/disputes/web/export.py`, `templates/export.html` |
| Demo and test cases from `web/demo.make_case` get the system steps (`skip_steps=` leaves some out) | `src/disputes/web/demo.py` |
| Tests | `src/tests/test_investigation_log.py` |

## Acceptance criteria
| AC | Test | Result |
|---|---|---|
| 54.1 required steps on every DRAFT_READY fixture case | `test_every_draft_ready_case_has_its_required_steps_and_the_chain_verifies` (200 v1 fixtures) | pass |
| 54.2 SoR account not found gives NOT_FOUND and ESCALATED / EVIDENCE_MISSING, no VERIFY | `test_sor_account_not_found_logs_not_found_and_escalates` | pass |
| 54.3 approve blocked, manual check clears it, both audited | `test_approve_blocked_until_a_manual_check_covers_the_missing_step` | pass |
| 54.4 export lists steps in order with result and evidence IDs | `test_export_lists_steps_in_order_with_results_and_evidence` | pass |
| 54.5 skip needs two admins and is audited; table is `verified=false` and live mode refuses it | `test_skipping_a_step_type_needs_two_admins_and_is_audited`, `test_checklist_table_is_r35_unverified_and_live_mode_refuses_it` | pass |
| 54.6 `audit verify` passes; step events carry `tenant_id` | same test as 54.1 | pass |
| 54.7 `covers_step_type` must name the missing type | `test_manual_check_without_the_missing_type_does_not_clear_it` (null and another type) | pass |

## Decisions and limits
- Manual steps never feed the rules. A NOT_FOUND manual check can clear a missing-step blocker but cannot turn EVIDENCE_MISSING into VERIFY.
- UNAVAILABLE results do not count as a recorded step, so an LLM outage or an unreadable attachment leaves the step missing until a human covers it.
- Fixed in the UI update below: the export now uses the effective config for "missing".
- The checklist covers PAYMENT_HISTORY only. Other categories need PM input on their required steps before they are added (flagged to the PM).
- Test helper `events()` in `test_web_actions.py` now leaves out the system INVESTIGATION_STEP events written at case set-up; the chain test reads every event.

## Update 2026-12-06: /ops checklist UI and export polish (UX-54.1 to UX-54.11)
| UX AC | How | Test (`src/tests/test_investigation_ui.py`) |
|---|---|---|
| 54.1 first panel; tally in the decision panel | `templates/_investigation.html` included first in the case body | `test_clean_case_is_one_line_and_first_panel` |
| 54.2 clean case is one line; full list in closed `<details>` | `views.investigation_panel` | same |
| 54.3 no raw enums on the page | one label table `investigation.log.PLAIN_LABELS`, plus source and result labels in `views.py`; blocker text uses plain words | visible-text grep in two tests |
| 54.4 Approve `disabled` with the blocking steps named and linked | `ops_case.html` | `test_blocked_case_disables_approve_names_and_links_the_step` |
| 54.5 form open when blocked, Covers pre-set | `_investigation.html` | same |
| 54.6 labels, values kept, `role="alert"` summary, inline error | `app.py` re-renders with `mform` | `test_manual_step_errors_keep_values_and_success_lands_on_the_row` |
| 54.7 lands on the new row, `role="status"` tally notice, Approve re-enables | redirect to `#step-<seq>` | same |
| 54.8 export lead sentence, plain results, When (UTC), table note | `export._investigation`, `export.html` | `test_export_section_follows_summary_with_lead_sentence` |
| 54.9 no inline script or style; focus ring | CSS only (`:focus-visible`) | `test_panel_has_no_inline_script_or_style_and_claim_safe_copy` |
| 54.10 claim-safe copy; table labelled placeholder | same | same |
| 54.11 clean panel at most 120 px at 1366×768; blocked callout and Approve blocker above the fold | measured with Playwright: clean 112 px; callout bottom 327 px, blocker bottom 621 px | manual measurement (screenshots in project files `dev/r54-ui/`) |

Also: the export now uses the effective config, so an approved skip is not listed as missing (`test_export_uses_the_approved_checklist_skip`), and a case with no attachments logs ATTACHMENT as NOT_APPLICABLE, which counts as recorded (`test_no_attachments_is_not_applicable_counts_as_recorded_and_does_not_block`).

Not built: the optional evidence file upload on the manual step form (needs R-33 file storage) and linking evidence IDs from the form. Manual steps (any result) are shown with the exceptions so a reviewer always sees human-added steps.

UX review of PR #30 (change 1): the checklist table now carries `nothing_found_is_normal: true` for NOTES_STRUCTURED, NOTES_FREE_TEXT and PRIOR_DISPUTES. In /ops their NOT_FOUND shows as a neutral "None on file" and is not an exception; the outcome rule step is never an exception and reads "Proposes Verify / Modify / escalation". The export is unchanged. Test: `test_routine_nothing_found_and_rule_step_are_not_exceptions`.
