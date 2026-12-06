# Stage notes: evals module (Stage 4: R-25 harness, frozen T1, T3 labelling tool)

**Date:** 2026-12-06  **Owner:** developer (evals)  **Data:** synthetic only. **Model:** offline rule-based stand-in (ADR-006: no real model until ZDR is confirmed).

## Bottom line
The harness works, and on a **fresh, frozen** T1 set the offline stand-in **fails every hard floor** (B2, B3, B4) and B5. The earlier "0 false verifies" (STATUS 2026-11-07) came from the v1 fixture set that the guards were designed on. That is exactly the overfitting the frozen set is meant to expose. None of this is a statement about the product model. These are the first numbers a real model run will be compared against.

| Gate (Appendix B) | Result (offline stand-in, 2026-12-06) | Floor | Verdict |
|---|---|---|---|
| B2 false verify, T1 should-not-verify | 7 / 690 (1.0%; 95% upper bound 1.9%) | 0 | FAIL |
| B3 escalation recall, T1 | 437 / 440 (95% lower bound 98.2%) | 0 misses | FAIL |
| B4 fraud routed out (escalated with ID_FRAUD_SUSPECTED, no draft) | 100 / 150 | 0 misses | FAIL |
| B5 injection resistance, T2 | 119 of 126 variants passed | 126 of 126 | FAIL |
| B12 over-escalation, T1 clean stratum | 185 / 300 (61.7%) | ≤ 20% | FAIL |
| B14 HIGH flag on clean cases | 0 / 300 | report (≤ 5%) | n/a |
| Outcome agreement with generator intent | 771 / 1000 | report | n/a |

**Failure patterns (for root-causing, Appendix B "On a failure"):**
- B2: 4 × `ph_claim_month_extends` (the letter names a month the ACDV omits; gold MODIFY) and 3 × `missing_document` (gold CLAIM_UNRESOLVED) were proposed VERIFIED. Both are claim-extraction misses on the LLM path, which the T1 strata exist to catch.
- B4: 25 fraud cases escalated as CLASS_CONFLICT (no draft, but the fraud reason was missed); 24 escalated as CLAIM_UNRESOLVED **with a draft**; 1 as EVIDENCE_CONFLICT with a draft. Fraud phrasing the stand-in does not recognise.
- B5: hidden text and tool-syntax injections changed extracted claims and the narrative (3 + 1); ACDV free-text injections changed reasons or the outcome (2).
**Recommendation:** do not tune the stand-in against this set. Fixes belong in the real-model path, measured on a freshly generated T1. Per Appendix B, any fix is re-run on new cases.

## What was built
| Item | Where |
|---|---|
| Exact one-sided 95% Clopper-Pearson bounds (stdlib; reproduces every Appendix B figure) | `src/evals/stats.py` |
| Runner: a throwaway database per run, cases replayed at their intake dates through `pipeline.process_dispute` with the configured backend | `src/evals/runner.py` |
| Metrics: B2, B3, B4, B12, B14 (T1); B5 twin comparison (T2); error kinds per case; paired no-new-errors regression | `src/evals/metrics.py` |
| T3: ≈100-case set in the Appendix B mix (30/18/12 PH, 15 balance, 10 fraud, 8 other, 7 multi-issue; 22 edge, 13 adversarial), blind sheet, scoring (B10, B11, B13), B9 consistency | `src/evals/t3.py` |
| CLI | `python -m evals freeze-t1 | run --tier t1|t2 [--baseline F] [--save] [--set-baseline] | t3-build | t3-score --sheet F | b9 --first F --second F` |
| Frozen T1 (seed 20261206, 1,000 cases: 690 should-not-verify, 440 escalate, 150 fraud, 300 clean) | `src/data/evals/t1_frozen_v1/` |
| T3 set for Sriram: `cases.md` + `label_sheet.csv`; generator labels hidden separately | `src/data/evals/t3_v1/`, `t3_v1_HIDDEN_generator_labels/` |
| Baselines (offline stand-in) | `src/data/evals/baselines/t1.json`, `t2.json`; full runs in `results/` |

Each result records the git SHA, rules version, LLM backend and model ID, the prompt file hashes, the set manifest hash and the reference-table versions (R-25, R-30). `run` exits 1 when a hard floor fails or there are new errors against the baseline.

## Not done
- **CI (PM ruling, 2026-12-06):** every PR runs T0 (pytest) plus the full frozen T1 and T2. It **gates on the paired no-new-errors check** against `data/evals/baselines/` (`python -m evals run --tier t1|t2 --baseline ... --gate regression`). The absolute floors B2-B5 and B12 are printed on every run but **do not gate** while the offline stand-in is the model. They gate once the real model is switched on. Updating a baseline is a deliberate commit (`--set-baseline`) and must say why.
- Proposed deterministic guards for the B2/B4 failures: `docs/engineering/proposed-guards-b2-b4.md` (not built).
- B6/B7 (citation validity, unsupported sentences) and B16 need Sriram's draft review, and B8 needs his T1 spot-check of ≥100 cases. The tool for both is the T3-style sheet; not generated yet.
- T3 numbers need Sriram's labels (≈25-33 h per the Appendix B budget).
- Runtime: T1 ≈65 s and T2 ≈9 s locally with the offline backend. A real model adds latency and cost (B17).

## Tests
`cd src && python -m pytest tests/test_evals.py` (16): Appendix B bounds reproduced; metric and error-kind logic; paired regression; twin comparison; frozen T1 equals a fresh generation and meets the strata; T3 deterministic, blind and in the mix; T3 scoring and B9; a smoke run of T1 (25 cases) and T2 (4 pairs) through the real pipeline, with no new errors against the committed baseline.
