# R-60 Account status investigation: core modules (stage note)

Developer, 2026-12-08. Spec: `docs/product/roadmap-2026-12.md` §4b R-60 (requirements 1-4, AC-60.1 to 60.5), "Shared changes", PM ruling (3); §3 "Draft R-54 required steps" (ACCOUNT_STATUS); UX `docs/ux/batch2-design-notes.md` UX-60.1 to 60.6. Built as isolated modules, the same way as R-61 (`r61-balance.md`). **Not wired into the pipeline, decide(), the case view, the export, the generator mix or the next-cycle check yet.** The hook points below are for the integrator. Synthetic data only. Every status code, date convention and placeholder is `verified=false` (U6, U20) and has not been reviewed by counsel.

## What was built
| File | What |
|---|---|
| `src/disputes/rules/status.py` | `check_status(*, months, evidence, claims) -> CategoryCheck` (pure, deterministic), `parse_status_claim`, `export_lines(view)`. Written by the earlier agent. Fixed in this stage (below) |
| `src/disputes/reference_tables/account_status_map.json` | 8 placeholder statuses + 2 note types, `verified=false`. Auto-discovered by `reference.load` / `all_tables` (no registry to edit), so the R-35 gate sees it |
| `src/synthgen/status.py` | `add_status_fields`, `recompute_reported`, `set_history`, `add_furnished_status`, `add_identity_fields`; 17 scenarios (`STATUS_SCENARIOS`, `STATUS_EXPECTED`, `SHOULD_NOT_VERIFY`); independent oracle `status_findings` / `derive_status_gold`; `build_status_cases(seed, per_scenario)` |
| `src/disputes/web/templates/_status_section.html` | macro `status_section(s, manual_href="#manual-step")` for the case view |
| `src/disputes/web/templates/_status_export.html` | macro `status_export(s)` for `export.html` (package.css classes) |
| `src/disputes/reference_tables/investigation_checklist.json` | 11 ACCOUNT_STATUS entries (one contiguous block; version stays **0.4.0**; `source` updated) |
| `src/disputes/investigation/log.py` | step types `STATUS_HISTORY`, `REPORTED_STATUS`, `DATES_CHECK` and their plain labels |
| `src/disputes/web/static/app.css` | `/* R-60 account status */` block appended |
| `src/tests/test_status.py` | 69 tests (below) |

### Bugs fixed in `rules/status.py`
1. **Infinite loop:** `_months_between` compared month strings, so a disputed month of `9999-12` looped forever (`"10000-01" <= "9999-12"`). It now uses integer month indices. The timeline is also skipped for spans over 60 months (`TL_MAX_MONTHS`); the table still carries every fact.
2. **Crash on `0000-01`:** the month regex accepts year 0, and `date(0, …)` raises. A local `valid_month` now also requires year ≥ 1.
3. **Crashes on unhashable input:** a list or dict as a status, a history status or a note type raised `TypeError` (`x in dict`). Those values are now type-checked and become NO_DATA. Unreadable disputed months are stringified before deduplication, and an echoed bad status is cut to 40 characters.
4. **Claim parser gap:** "I paid this account in full" was not recognised. The fix affects the view summary only and changes no outcome.

## Data fields (synthetic SoR)
ISO date strings; `null` = blank / not applicable; a **missing key** = NO_DATA.
- **Account:** `status_history` [{`entry_id` H1.., `status`, `effective_date`}], `date_opened` (= existing `open_date`), `date_closed`, `dofd`, `date_paid`, `status_schema = "synthetic-status-0.1"`. These fields reach the rule through EV-ACCOUNT unchanged (`_account_content` only drops cycles/notes/transactions and SSN/DOB).
- **Cycle row:** `reported_account_status`, `reported_date_opened`, `reported_date_closed`, `reported_dofd`, `reported_date_paid` (as furnished for that cycle), `reported_compliance_condition_code` (placeholder `NONE_PLACEHOLDER`, never compared). They reach the rule through EV-CYCLE-<m> (`gather_evidence` copies the cycle row).
- **Notes:** a structured note of type `BANKRUPTCY` or `SETTLEMENT` (EV-NOTE-<n>) is a policy event at any date.
- **Identity (R-62 support):** `consumer.address` {line1, city, state "ZZ", zip "000NN", synthetic: true} and top-level `application_channel` ∈ {BRANCH, ONLINE, PHONE, MAIL} (placeholders), `identity_schema`.
- **Furnishing record (R-55):** each stored `cycles[]` row gets `account_status` (replaces `OPEN_PLACEHOLDER`), `date_opened`, `date_closed`, `dofd`, `date_paid` and `compliance_condition_code`. `furnishing.per_cra` expands the same values per CRA, because a furnisher sends the same data to every CRA it reports to. Per-CRA divergence is not modelled.
- Baseline (`add_status_fields`): CURRENT since the open date and nothing closed, paid or delinquent. Reported values equal our record as of each cycle date, so adding the baseline to any existing account changes no gold (tested on a `ph_verify` case). Status and DPD are independent in this stratum: no status scenario touches `dpd_at_cycle` or `reported_rating`.

## Rule IDs (all `R-60.*`, recorded by decide() as RuleFirings)
| Rule ID | Reason | When |
|---|---|---|
| R-60.EVIDENCE_MISSING | EVIDENCE_MISSING | any NO_DATA row: a cycle, value or key missing or unreadable, a status not in the table, no history entry on or before the cycle date, or a malformed or missing disputed month |
| R-60.CYCLE_CONFLICT | EVIDENCE_CONFLICT | several SoR rows for a disputed cycle |
| R-60.HISTORY_CONFLICT | EVIDENCE_CONFLICT | two history entries on one date with different statuses. The history is then unusable, so the status rows are NO_DATA and EVIDENCE_MISSING also fires |
| R-60.DOFD_MISMATCH | EVIDENCE_CONFLICT | any DOFD mismatch. **Never a Correction** |
| R-60.POLICY_EVENT | EVIDENCE_CONFLICT | a change into SETTLED or TRANSFERRED_OR_SOLD, or CHARGED_OFF→PAID_IN_FULL, dated inside the disputed period; or any BANKRUPTCY/SETTLEMENT note |
| R-60.POLICY_STATUS | EVIDENCE_CONFLICT | a status MISMATCH where either side is policy-heavy (settled, charged off, transferred or sold) |
| (other MISMATCH) | MODIFY | `Correction(month, "account_status" \| "date_opened" \| "date_closed" \| "date_paid", reported, ours)`; a blank record date is corrected to `""` |

## Hook points for the integrator
1. **Generator** (`synthgen/generator.py`):
   - Add `SCENARIOS.update(status.STATUS_SCENARIOS)` and `EXPECTED.update(status.STATUS_EXPECTED)`.
   - Add the names to the t1_frozen_v2 mix. 14 of the 17 scenarios are should-not-verify (`status.SHOULD_NOT_VERIFY`); with ≥11 cases each, the stratum gives ≥150.
   - Bump GENERATOR_VERSION.
   - `finish()` can re-run `_finalise_transactions` safely: status fields are untouched.
   - Optionally call `add_status_fields(d.account, d.rng)` in `_base` so every account carries status data. Its baseline changes no existing gold, but any change to the RNG stream changes byte-level fixtures, so this needs a new frozen set.
   - Call `add_identity_fields(acct, rng, address=acdv["consumer"]["address"])` where R-62 needs a matching address.
2. **Oracle** (`synthgen/oracle.derive_gold`): for category sets containing ACCOUNT_STATUS (R-07 v2), merge `status.status_findings(sor_account, months)` (`reasons`; `corrections` already in the gold `{month, field, reported, corrected}` shape). ACCOUNT_STATUS-only cases can use `status.derive_status_gold` as is.
3. **Furnishing** (`synthgen/furnishing.build`): call `status.add_furnished_status(rec, acct)` per account. It is a no-op for accounts without `status_schema`.
4. **Next-cycle file and R-57 check (AC-60.4): not done, and needed.**
   - `synthgen/nextcycle.py` rows carry only `payment_history: {month: rating}`.
   - `disputes/cycle.compare` looks every change up in `payment_history[month]` whatever its `field`. A status or date correction would therefore be compared against a payment rating. That gives a false MISMATCH, or a false CONFIRMED if the values happen to collide.
   - **Needed:** a per-field map in the file row, e.g. `fields: {account_status: {month: value}, date_opened: {...}, date_closed: {...}, date_paid: {...}, current_balance: {...}, amount_past_due: {...}}` with `payment_history` kept as is. `nextcycle.build` writes `row["fields"][c["field"]][c["month"]]` for every non-rating change, and `cycle.compare` reads `payment_history` when `field` is `payment_rating` and `fields[field]` otherwise.
   - Agree on blank: a date corrected to blank has `to = ""`, and the file must carry `""`, not null, or compare must normalise both.
   - `dofd` never appears in a correction, so the file need not carry it.
   - The background rows should also gain `fields`.
5. **Pipeline** (`workflow/pipeline.py`): when ACCOUNT_STATUS ∈ categories, call `check_status(months=<disputed months>, evidence=<gathered>, claims=<mapped claims>)` and persist `check.view` with the case. Write the steps:
   - `STATUS_HISTORY`: FOUND with EV-ACCOUNT when `status_history` is non-empty; NOT_FOUND when it is missing or empty; CONFLICT on HISTORY_CONFLICT.
   - `REPORTED_STATUS`: MATCH or MISMATCH from the `account_status` rows, with the EV-CYCLE IDs; UNAVAILABLE if any status row is NO_DATA. Detail should say that the compliance condition code is a placeholder and is not compared.
   - `DATES_CHECK`: MATCH or MISMATCH from the date rows; CONFLICT on DOFD_MISMATCH; UNAVAILABLE on NO_DATA.
   - The shared steps (ACDV, attachments, SoR account, notes, furnishing record, prior disputes, claims) as for BALANCE.
6. **decide()**: consumes the CategoryCheck per the `categories.py` contract; nothing extra. K1 claim rules still apply: the checker only summarises status claims (`view.claims`).
7. **Case view** (`ops_case.html`): `{% from "_status_section.html" import status_section %}{% if status %}{{ status_section(status) }}{% endif %}`. `manual_href` defaults to `#manual-step`; evidence links use the existing `#ev-<id>` anchors. For the UX-MC strip: `view.headline`, `view.result` / `result_words`, `view.differs_fields`, `view.no_record_fields`, `view.also_line`.
8. **Export**: `ex["status"] = view` in `web/export.py`; in `export.html` add `{% from "_status_export.html" import status_export %}{% if ex.status %}{{ status_export(ex.status) }}{% endif %}`. `export_lines(view)` serves plain-text exports.
9. **Checklist**: already in the table. `missing_required(steps, ["ACCOUNT_STATUS", …])` gives the union for multi-category cases. Once step 5 writes the three steps, AC-60.5 holds end to end.
10. **Evidence minimisation (flag):** with `add_identity_fields`, EV-ACCOUNT now carries `consumer.address`. If R-62 only needs a match result, add `address` to `evidence._CONSUMER_EXCLUDE` and compare it as a digest, like SSN and DOB.

## Ambiguities resolved (please confirm; PM may overrule)
1. **"As of the cycle":** our status = the last history entry dated on or before that cycle's `cycle_date`. A SoR date after the cycle date counts as blank for that cycle. This is a synthetic assumption, not a Metro 2 rule.
2. **Policy-heavy status mismatch** (e.g. we report Delinquent and our record says Charged off) is escalated (R-60.POLICY_STATUS), never corrected. The PRD names only policy *events*; this is a developer ruling and needs PM confirmation.
3. **Disputed period** for events: first day of the earliest valid disputed month to the last day of the latest one. A change dated after the last cycle date but inside that month still escalates.
4. **Notes:** BANKRUPTCY and SETTLEMENT notes escalate whatever their date ("any bankruptcy or settlement note"). HARDSHIP and similar notes are not status events here; the PH rule still handles them for payment history.
5. **Every disputed cycle** is compared (ruling 3). Corrections are per cycle, so one MODIFY may carry several months of the same field.
6. **Compliance condition code** is carried as a placeholder and not compared. No CCC rule exists until the Metro 2 mapping is verified.
7. **Oracle claim convention** (same as R-61): VERIFY only when every claim is CONTRADICTED; otherwise CLAIM_UNRESOLVED from decide()'s K1. The rule itself never raises CLAIM_UNRESOLVED.
8. **Furnished values are the same for every CRA.** The rule reads the cycle row, not EV-FURNISHING, like R-61 does.

## Tests run (2026-12-08)
`.venv/bin/python -m pytest tests/test_status.py tests/test_balance.py tests/test_investigation_log.py tests/test_investigation_ui.py tests/test_hardening_attacker.py::test_templates_have_no_inline_script_style_or_handlers`: **119 passed** (69 in test_status.py). Also run: `tests/test_schema.py tests/test_rules_units.py`, 66 passed. The full suite was not run, because parallel routing work is in the tree.
- **AC-60.1:** seeded property test over 10,000 random accounts with damage (missing keys, junk values, duplicate rows, same-date history, policy notes, bad months). Outcomes: 1,609 would-VERIFY, 2,691 MODIFY, 5,700 escalated; 2,379 cases with a DOFD mismatch, 980 policy events, 2,051 policy-status mismatches, 1,816 cases with NO_DATA. The checks:
  - no `dofd` correction ever;
  - every MISMATCH row has a correction or an escalation, and a DOFD mismatch always fires DOFD_MISMATCH;
  - every NO_DATA row comes with EVIDENCE_MISSING;
  - with zero escalations, every non-MATCH row has a correction;
  - each correction equals its row's values.
  The rule's escalation reasons and corrections also **equal the independent oracle's** (`synthgen.status.status_findings`) on all 10,000 cases.
- **Rule fixtures:** clean verify; status, date-opened and blank-record MODIFY; the not-yet-happened convention; DOFD (shifted, blank either side, alongside another correction); AC-60.3 settled in period (rule ID in the view and the rendered section and export); settled before the period (no event); charged off then paid; transferred; bankruptcy and settlement notes; hardship not an event; 3 policy-status pairs; 15 missing or malformed variants; 6 malformed month lists; the `9999-12` hang; the too-long span; history conflict; cycle conflict; multi-cycle ruling 3; claim parsing.
- **AC-60.5:** the checklist requires the three status steps plus the shared steps. A MANUAL_CHECK covering a step clears it; UNAVAILABLE does not. Other categories are unchanged.
- **Stratum:** `build_status_cases(20261208, 15)` (255 cases, 17 scenarios) is deterministic. Every case matches its declared intent, and `check_status` over the real `gather_evidence` agrees with the oracle on every case. Furnishing records carry status, dates and the CCC placeholder per CRA per cycle, and the sending CRA is always furnished. Identity fields are synthetic. This agreement is circular in the R-26 sense (the same rules written twice) and is **not T3 evidence**. AC-60.2 (agreement and B2 on the frozen status stratum, reported on the scorecard) needs the generator and eval wiring.
- **Templates:** the table renders first. A claim `<script>` is escaped. The DOFD row shows "Differs, never changed by the system" with the amber supervisor-and-counsel note, and the section has no form or button. The policy event is an amber row under Status, naming the event, the date, the source, an evidence link and the rule ID. The SVG is `aria-hidden`, has no `style`, uses integer geometry identical to the view, and every band label and month appears outside the SVG. A NO_DATA row links to the manual step. Only problem cycles are listed. The export rows match the view order, with the DOFD note and the footer.

## Stubbed / not done
- Not wired (hooks 1 to 9). No t1_frozen_v2 numbers for ACCOUNT_STATUS. AC-60.2 and AC-60.4 are open until the generator, evals and R-57 changes land.
- Status codes, the as-of convention, policy-heavy flags and the CCC placeholder are synthetic, `verified=false`, with a practitioner check (U20). DOFD handling and the policy escalations need counsel review (U3, U10).

## PM rulings and UX review fixes (developer, 2026-12-08, PR #51)
- **PM ruling 2026-12-08 (4):** a policy-heavy status mismatch always escalates (R-60.POLICY_STATUS, EVIDENCE_CONFLICT) and is never corrected. Ambiguity 2 above is confirmed. Test: `test_policy_heavy_status_mismatch_is_escalated_never_corrected` now also checks two cycles and runs the check through `decide()` (ESCALATED, no `account_status` correction).
- **PM ruling 2026-12-08 (5):** a date inside an account-status or account-date claim ("I opened this account in March 2019") no longer widens the disputed months (R-08). `rules/evidence.widening_claim_months` drops the months of claims typed ACCOUNT_STATUS or DATE whose text has a status or account-date cue (opened, closed, first delinquency, charge-off, settled, transferred, sold, paid off or in full, status, bankrupt). Every other claim type still widens, and G-b1 letter months are unchanged. The pipeline records the months it did not widen in EVIDENCE_GATHERED (`date_claim_months_not_widened`). The claim is still compared in DATES_CHECK. Tests: `test_ruling5_status_date_claims_do_not_widen_months` (st_date_opened_modify end to end: MODIFY of date_opened, months = the ACDV months) and `test_ruling5_payment_history_claim_months_still_widen`. On t1_frozen_v2 this fixes the 3 `st_date_opened_modify` errors listed under Known gaps in `batch2-evals.md`.
- **UX item 3:** when we report a date and our record has none (null, or a date after the cycle date), the row is **No record** (NO_DATA, amber) and escalates EVIDENCE_MISSING. It is never corrected to blank. For the DOFD, R-60.DOFD_MISMATCH (EVIDENCE_CONFLICT, supervisor with counsel) **also** still fires. That keeps the counsel escalation the UX review asked to keep. The reverse case (we report blank, our record has a date) is still a MISMATCH and is corrected, except for the DOFD. The independent oracle `synthgen.status.status_findings` follows the same rule (see `synthgen/label_rules.py`). The 10,000-case property test still agrees with the oracle on every case.
- **UX items 1 and 2:** the headline has one sentence per field across all compared cycles: "May 2026 cycle: status Delinquent matches our record. Date of first delinquency differs in 2 cycles (Apr, May 2026). A supervisor decides, with counsel." No cycle appears in a field name, and no codes. `differs_fields` and `no_record_fields` give one entry per field with a cycle count. The strip and section chip reads "Differs: date of first delinquency (2 cycles)".
- **"Matches · escalated" chip (UX section, PM ruling 2026-12-08 (2)):** a category whose fields all match but which escalated shows an amber chip "Matches · escalated". Its summary names the policy event ("All fields match. Settled on 13 Jun 2026, inside the disputed period: a supervisor decides."), its section opens by default, and the strip sorts Differs, then Matches · escalated, then No record, then Matches. The export "What was compared" uses the same words on an amber row. This is `web/categories_view.py` and is shared with R-61.
- **Guided G9:** pinned to the "shift" DOFD variant (our record has a DOFD and we furnish a different one), so the case matches its brief ("differs"). `guided_b2_v1` was regenerated. The record-blank variant is now "No record" (item 3), which G9 does not show. The builder also had a stray `FIXTURE_DIR` pointing at `<repo>/data`, which is now removed.
- Not done (UX follow-ups, open in HANDOFFS): items 4 (earlier-cycle rows as a sub-group or folded into the field row), 5 (one DOFD counsel note under the table on the case page), 6 (timeline only for more than 3 cycles, full width) and 14 (evidence IDs as words on the case page). Observation, not changed: the status section's "Differs" chip is still amber (`res-chip-amber`), while the strip's is red. Item 7 fixed this only for the balance row.
