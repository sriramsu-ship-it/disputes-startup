# R-61 Balance investigation: core modules (stage note)

Developer, 2026-12-08. Spec: `docs/product/roadmap-2026-12.md` §4b R-61 (AC-61.1 to 61.5), the shared changes block, PM ruling (4); UX `docs/ux/batch2-design-notes.md` UX-61.1 to 61.7. Built as isolated modules beside the parallel R-60 work. **Not wired into the pipeline, decide(), the case view or the export yet**: the hook points below are for the integrator. Synthetic data only; every value is placeholder (U6, U20).

## What was built
| File | What |
|---|---|
| `src/disputes/rules/balance.py` | `check_balance(*, months, evidence, claims, tolerance_cents=0) -> CategoryCheck` (pure, deterministic); `parse_payment_claim`; `money`; `export_lines(view)` (plain-text export section) |
| `src/synthgen/balance.py` | `add_balance_fields(acct, rng)`, `recompute(acct)`, 11 scenarios (`BALANCE_SCENARIOS`, `BALANCE_EXPECTED`), independent oracle `balance_findings` / `derive_balance_gold`, standalone `build_balance_cases(seed, per_scenario)` |
| `src/disputes/web/templates/_balance_section.html` | macro `balance_section(b, manual_href="#manual-step")` for the case view |
| `src/disputes/web/templates/_balance_export.html` | macro `balance_export(b)` for `export.html` (package.css classes) |
| `src/disputes/reference_tables/investigation_checklist.json` | 0.3.0 → **0.4.0**: 10 BALANCE entries (shared steps + LEDGER_WINDOW + BALANCE_RECON); `verified=false`, source updated |
| `src/disputes/investigation/log.py` | `BALANCE_RECON` step type and plain label (appended after the label table) |
| `src/disputes/web/static/app.css` | `/* R-61 balance */` block appended |
| `src/tests/test_balance.py` | 30 tests (below) |

## Data fields (synthetic SoR)
All money is integer cents. Existing fields are kept; `synthgen.balance.add_balance_fields` adds:
- **Cycle row:** `balance_cents`, `past_due_cents` (our record); `reported_balance_cents`, `reported_past_due_cents` (as furnished for that cycle). Existing `cycle_date` is the reported date. Legacy `balance` (dollars) is reset to `balance_cents // 100` on balance-stratum accounts only.
- **Ledger posting:** existing `txn_id`, `posted_date`, `type`; new `amount_cents` = **signed effect on the balance** (PAYMENT/PAYOFF/CREDIT negative; PURCHASE/INTEREST/LATE_FEE positive). Legacy `amount` (positive dollars) kept. One PURCHASE and one INTEREST posting per cycle are added.
- **Account:** `balance_start_cents`, `balance_schema = "synthetic-balance-0.1"`.
- Postings reach the rule through the existing evidence convention: `EV-CYCLE-<month>.content.ledger_transactions` (posted that calendar month; window = disputed months ±2). No change to `evidence.py`.

## Rule IDs (all `R-61.*`, recorded by decide() as RuleFirings)
| Rule ID | Reason | When |
|---|---|---|
| R-61.EVIDENCE_MISSING | EVIDENCE_MISSING | any NO_DATA row (cycle, value missing or non-integer), or no / malformed disputed month |
| R-61.NO_AGREED_BALANCE | EVIDENCE_MISSING | no usable cycle before the earliest disputed month in the evidence (PM ruling 4) |
| R-61.LEDGER_INCOMPLETE | EVIDENCE_MISSING | a calendar month between the agreed and reported cycles has no EV-CYCLE (its postings were never retrieved) |
| R-61.LEDGER_MALFORMED | EVIDENCE_MISSING | a posting with an unreadable date or amount, or one txn_id with two contents |
| R-61.CYCLE_CONFLICT | EVIDENCE_CONFLICT | several SoR rows for the agreed or reported cycle |
| R-61.LEDGER_UNRECONCILED | EVIDENCE_CONFLICT | agreed balance + window postings ≠ our cycle balance (AC-61.3; no correction) |
| R-61.CLAIM_NO_POSTING | CLAIM_UNRESOLVED | a payment/payoff claim with no matching credit posting (AC-61.4) |

Corrections: `Correction(reported_month, "current_balance" | "amount_past_due", reported, sor)` only when the ledger reconciles. Invariants (AC-61.1, property-tested): NO_DATA ⇒ EVIDENCE_MISSING; MISMATCH ⇒ correction or escalation; correction ⇒ ledger reconciles.

## Hook points for the integrator
1. **Generator** (`synthgen/generator.py`): (a) in `finish()`, run `_finalise_transactions` only if `d.account.get("balance_schema") is None` (otherwise it overwrites the balance ledger); (b) `SCENARIOS.update(balance.BALANCE_SCENARIOS)`, `EXPECTED.update(balance.BALANCE_EXPECTED)`, add the names to the t1_frozen_v2 mix (≥150 should-not-verify BALANCE cases: `bal_ledger_conflict`, `bal_claim_no_posting`, `bal_claim_near_miss`, `bal_no_prior_cycle`, plus the MODIFY ones); (c) in `oracle.derive_gold`, for category sets containing BALANCE (R-07 v2), merge `balance.balance_findings(sor_account, months, claims)` (reasons, corrections in `{month, field, reported, corrected}` shape, field results); BALANCE-only cases can use `balance.derive_balance_gold` as is; (d) optionally carry `balance_cents` in `furnishing.build`; (e) bump GENERATOR_VERSION. Existing scenarios are untouched; `sc_balance` / `class_conflict` / `multi_issue` still use the legacy dollar `balance`.
2. **Pipeline** (`workflow/pipeline.py`): when BALANCE ∈ categories, call `check_balance(months=<disputed months>, evidence=<gathered>, claims=<mapped claims>, tolerance_cents=<config>)`. Needs a config key (suggest `balance_tolerance_cents`, default 0, ADMIN proposal + approval like other config). Log steps: `LEDGER_WINDOW` (FOUND with the EV-CYCLE IDs, NOT_FOUND when none) and `BALANCE_RECON` (MATCH / MISMATCH / CONFLICT, or UNAVAILABLE on R-61.EVIDENCE_MISSING / NO_AGREED_BALANCE / LEDGER_*; evidence IDs from `rows`). Persist `check.view` with the case.
3. **decide()**: consumes the CategoryCheck per the contract; nothing extra.
4. **Case view** (`ops_case.html`, under the "What was compared" strip): `{% from "_balance_section.html" import balance_section %}{% if balance %}{{ balance_section(balance) }}{% endif %}`; `manual_href` defaults to `#manual-step` (the R-54 form anchor). For the UX-MC strip: `view.headline`, `view.balance_result`, `view.reconciled`, `view.diff`.
5. **Export**: set `ex["balance"] = view` in `web/export.py`; in `export.html` `{% from "_balance_export.html" import balance_export %}{% if ex.balance %}{{ balance_export(ex.balance) }}{% endif %}`. `package/render.py` uses the same template dir, so PDF/zip follow. `export_lines(view)` exists for any plain-text export.
6. **Next-cycle check (R-57)**: `synthgen/nextcycle.py` and the R-57 comparison only carry `payment_history`. A `current_balance` / `amount_past_due` correction needs those fields in the next-cycle file and check, or AC-60.4-style coverage fails for balance. Not built here (outside my files).

## Ambiguities resolved (please confirm; PM may overrule)
1. **Agreed cycle.** Last cycle before the earliest disputed month *in the evidence* (m-1, else m-2). If m-1 is missing but m-2 exists, m-2 is used and the missing m-1 ledger raises LEDGER_INCOMPLETE. A malformed agreed row is NO_AGREED_BALANCE (no fallback to an older cycle). A cycle older than m-2 is outside the window and counts as missing.
2. **Reported cycle** = latest valid disputed month. Intermediate disputed cycles are not reconciled individually (only agreed → reported). Question for PM: should every disputed cycle reconcile (stricter, like R-60 ruling 3)?
3. **Ledger window** = postings with agreed `cycle_date` < `posted_date` ≤ reported `cycle_date`.
4. **Tolerance** applies only to reported vs SoR (both fields); the ledger reconciliation is exact (our own two records). Rendered as "Differences under $X are treated as equal (tenant setting)." where X = tolerance + 1 cent.
5. **Amount past due** is not reconciled against the ledger (no past-due semantics in postings). Its correction is proposed only when the balance ledger reconciles ("mismatch with a reconciled SoR").
6. **Reported values** come from the cycle row (`reported_*_cents`), like R-09's `reported_rating`, not from EV-FURNISHING. Per-CRA divergence of furnished balances is not handled.
7. **Claims.** `domain.Claim` has no structured amount or date, so balance.py extracts them from the located quote. A payment claim needs a payment word and a `$` amount, or a payoff phrase ("paid it off", "paid in full"). Match: a credit posting (amount < 0) with the exact claimed amount when one is stated, posted on the claimed date or up to 7 days after (`POSTING_LAG_DAYS`, synthetic assumption), or in a claimed month when no date is stated; a match may fall outside the ledger window (e.g. after the cycle date). A claim with no amount, date or month cannot be mapped → CLAIM_NO_POSTING. Dates without a year take the reported cycle's year (the year before when that would be >62 days after the cycle date); US numeric dates without a year are ignored. Non-payment balance claims ("should be $X") are left to the field comparison and to decide()'s claim rule.
8. **"Cited" postings for the fold** (UX-61.5) = a single posting whose amount exactly explains the reported difference (also named in the headline) plus claim-matched postings. Shown: those plus the earliest others up to 8; the rest sit in one `<details>` row placed before the ledger sum (a `<details>` cannot sit between table rows).
9. **No-agreed panel** also drops the past-due difference row (UX-61.7: values side by side, no difference row).
10. **Months.** No valid disputed month → NO_DATA rows + EVIDENCE_MISSING (decide()'s MONTHS_UNDETERMINED still fires upstream). Open question for PM: a balance-only ACDV often names no month; should the pipeline default to the latest SoR cycle for BALANCE instead of MONTHS_UNDETERMINED?

## Tests run (2026-12-08)
`.venv/bin/python -m pytest tests/test_balance.py tests/test_investigation_log.py tests/test_investigation_ui.py tests/test_rules_units.py tests/test_schema.py tests/test_determinism.py tests/test_coverage_and_tags.py -q`: **all passed** (30 in test_balance.py). `test_hardening_attacker.py::test_templates_have_no_inline_script_style_or_handlers` passes with the two new templates. Full suite not run (parallel R-60 work in the tree).
- AC-61.1: seeded property test, 10,000 random cases (874 would-VERIFY, 769 MODIFY, 8,357 escalated; 2,983 with an independently computed unreconciled ledger). No VERIFY with a MISMATCH, NO_DATA or unreconciled ledger; no correction without reconciliation; every NO_DATA with EVIDENCE_MISSING.
- AC-61.2/61.3/61.4, no agreed balance, ledger gap, malformed posting, cycle conflict, tolerance, claim matching (7 parametrised cases): fixtures pass.
- AC-61.5: checklist entries required; a MANUAL_CHECK covering BALANCE_RECON satisfies it; PAYMENT_HISTORY checklist unchanged.
- Stratum: `build_balance_cases(20261208, 15)` (165 cases, 11 scenarios) is deterministic, every case matches its declared intent, and `check_balance` over the real `gather_evidence` agrees with the independent oracle on every case. This is circular in the R-26 sense (same rules written twice) and is not T3 evidence.
- Templates: rendered with a Jinja environment over `web/templates` with autoescape (same as `package/render.py`); escaping of a `<script>` in a claim quote, red row with no correction wording, amber no-posting row with the manual-step link, no-agreed panel without a difference row, fold keeping the claimed posting visible, export row order and evidence IDs.

## Stubbed / not done
- Not wired (hook points 1 to 6). No eval numbers on t1_frozen_v2 for BALANCE yet.
- Posting lag (7 days), the past-due formula and the transaction types are synthetic assumptions, `verified=false`, practitioner check U20.
- Not reviewed by counsel; R-61 creates no deadline or statutory computation.
