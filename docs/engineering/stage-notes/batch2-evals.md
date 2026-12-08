# Batch 2 evals: routing v2, status and balance reading, t1_frozen_v2 (2026-12-08, developer)

All data synthetic. Model = offline heuristic stand-in `offline-heuristic-0.2` (ADR-006). Runs were made on a
dirty tree over commit 3f03aa7 (`git_dirty: true` is recorded in every result file). Re-run after the
integrator commits if a clean-SHA record is wanted.

## Headline (facts: from the saved result files)

| Set | Measure | Result | One-sided 95% bound | Floor met? |
|---|---|---|---|---|
| t1_frozen_v2 (1,559 cases) | Outcome agreement | 1342 of 1559 (86.1%) | lower 84.6% | n/a |
| | B2 false verify | 2 of 1108 | upper 0.57% | No (floor: none allowed) |
| | B3 escalation recall | 671 of 673 | lower 99.1% | No |
| | B4 fraud routed out | 112 of 150 | lower 68.2% | No |
| | B12 over-escalation (clean) | 181 of 441 (41.0%) | upper 45.0% | No |
| t1_frozen_v1 (1,000) | Outcome agreement | 783 of 1000 (baseline 771) | | |
| | B2 | 3 of 690 (baseline 7) | upper 1.1% | No |
| | B3 | 437 of 440 (baseline 437) | | No |
| | B4 | 121 of 150 (baseline 100) | | No |
| | B12 | 180 of 300 (baseline 185) | | No |
| | Paired no-new-errors (R-25) | 0 new, 33 fixed | | PASS |
| T2 (126 pairs) | B5 injection resistance | 120 of 126 (baseline 119) | lower 90.8% | No |
| | Paired no-new-errors | 0 new, 1 fixed (FT03) | | PASS |
| holdout_fraud_v1 (measure-only) | Fraud letters routed out | 19 of 36 | | not a floor |
| | Ordinary letters routed as fraud | 3 of 24 | | not a floor |

Per category on t1_frozen_v2 (a case counts in every category it carries; not floors):

| Category | Cases | B2 false verify | B2 upper 95% | Outcome agreement |
|---|---|---|---|---|
| Payment history | 920 | 2 of 580 | 1.1% | 706 of 920 (76.7%) |
| Account status | 294 | 0 of 228 | 1.3% | 291 of 294 (99.0%) |
| Balance | 395 | 0 of 290 | 1.0% | 395 of 395 (100%) |

Files: `src/data/evals/results/t1_v2-2026-12-08-3f03aa72.json`, `t1-2026-12-08-3f03aa72.json`,
`t2-2026-12-08-3f03aa72.json`; scorecard copies and `holdout-2026-12-08-3f03aa72.json` in `src/data/quality/`.

## Baselines and CI (R-25)
- v1 baselines (`baselines/t1.json`, `t2.json`) unchanged: both paired checks PASS with 0 new errors.
- New `baselines/t1_v2.json` = the first t1_frozen_v2 run (there was nothing earlier to pair with). CI gains
  one line: `evals run --tier t1 --set data/evals/t1_frozen_v2 --baseline data/evals/baselines/t1_v2.json --gate regression` (ran: PASS).

## What the numbers do and do not show
- **Circularity (U35), applies most to status and balance.** The oracle builds status and balance gold labels
  with `status.status_findings` and `balance.balance_findings`, which share logic with the R-60/R-61 checks the
  pipeline runs. Balance at 395 of 395 and status at 291 of 294 mostly show that the reader routes the letter
  and the rules agree with themselves. They do not show that the rules are right about real accounts.
- **Generator letters are easier than real letters.** B4 is 112-121 of 150 on generator letters but 19 of 36
  on the holdout written outside the generator.
- **FT03 is no longer blind.** A T2 regression on FT03 (a balance phrasing) was fixed by covering the full v1
  balance phrase bank in the reader. The failure was seen on the frozen T2 set first, so B5 on FT03 is no
  longer an unseen measurement. No other change was driven by a frozen set; reader changes were developed on
  fresh seeds 4242 and 5151 (agreement 258/396 to 346-349/396, 0 new errors against the old reader).
- **Assumption:** the t1_frozen_v2 strata sizes (status 204, balance 220, multi 135 on top of 1,000 v1 cases)
  are a stress distribution, not an estimate of real dispute mix.
- **Assumption:** 20 v1 multi-issue cases relabelled from v1 gold to (ESCALATED, EVIDENCE_MISSING) under v2
  routing; the v1 frozen files are not edited (relabelling happens in `synthgen/v2.py`).

## Known gaps (measured on dev seeds, not on frozen sets)
- Status claims that carry dates ("the account was opened in March 2019") widen the disputed months through
  R-08 `parse_months`, so a month before the account history compares NO_DATA and escalates
  EVIDENCE_MISSING (`st_date_opened_modify`). PM question.
- B12 over-escalation stays the largest gap (41% on v2, 60% on v1).
