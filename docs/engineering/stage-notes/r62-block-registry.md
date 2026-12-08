# R-62 Identity-theft block registry, with guards G-a1 and G-a2

Spec: `docs/product/roadmap-2026-12.md` §4b R-62 (AC-62.1 to 62.6) and the eval-guard rulings of 2026-12-08. Design: `docs/ux/batch2-design-notes.md` R-62 (UX-62.1 to 62.6). Synthetic only. Nothing here computes a statutory deadline (ADR-010); timing and scope of 605B and 623(a)(6) are for counsel.

## Built
- **Registry** (migration 0080, `account_blocks`; `disputes/blocks.py`). A block holds the account, its bureaus, the scope (whole tradeline, or listed fields: status, balance, payment history from a month, dates), the source, the reference, the received date, who recorded it, and its status (ACTIVE or RELEASED).
  - Only a SUPERVISOR records or releases a block. Other roles get a 403 with an `ACCESS_DENIED` audit event (AC-62.3).
  - A release needs a reason of at least 10 characters and a client-confirmation reference. It is audited with the old and new state, and it is never automatic (AC-62.4). A release also closes the block's open alerts.
  - Recording without a case (PM ruling 2026-12-06): the source must be a bureau notice or a consumer report, and the reference and received date are required. "Client decision" is offered only on a case.
- **Pipeline** (`workflow/pipeline.py`):
  - Every classified case logs a `BLOCK_REGISTRY` step, FOUND or NOT_FOUND.
  - An active block adds the new closed-list reason **BLOCKED_ACCOUNT** (rule `R-62.BLOCKED_ACCOUNT`), so the case can never be proposed as VERIFY. A property test covers this (AC-62.2).
  - Fraud-routed cases log the IDENTITY_FRAUD steps before the automatic handoff: `BLOCK_REGISTRY`, `RED_FLAGS` and `ACCOUNT_OPENING` (item 4).
    - `RED_FLAGS` compares name, SSN last 4 and date of birth with the system of record. It compares salted digests carried on the `Dispute` and never stores the values: the stored dispute artifact drops the digests, and the step detail says only "matches" or "differs". The system of record holds no address, so the address is reported as "not held".
    - `ACCOUNT_OPENING` records the open date. The application channel is not in the mock system of record, so the step says so.
- **Handoff gate** (AC-62.5): `handoff.open_handoff` refuses an ID-fraud case while any IDENTITY_FRAUD step is missing. A system step that came back UNAVAILABLE counts as missing, and a manual step can cover a missing one. If the system of record is down, the automatic handoff waits and writes `CLIENT_HANDOFF_WAITING`. The case page shows a disabled "Hand to the client" button that lists the missing steps.
- **Blocked-data alert** (`cycle.py`, AC-62.1): the next-cycle check opens a `BLOCKED_DATA` alert when a blocked bureau's row carries blocked data, and closes it when a later file no longer does. Re-running the same file changes nothing (R-57).
  - The placeholder file schema carries only payment history, so a block of status, balance or dates alone cannot be checked yet. The registry page says so. Per the PM ruling of 2026-12-08, R-60 extends the file, and also adds address and application channel to the synthetic system of record.
- **Open cases on a newly blocked account** (UX review of #45, spec 2c): recording a block re-evaluates the account's cases in Draft ready, In review, Awaiting second approval, Approved or Escalated. Each gets BLOCKED_ACCOUNT and a new DECISION version proposing escalation (rule `R-62.BLOCKED_ACCOUNT`), and moves to ESCALATED (`BLOCK_APPLIED_TO_CASE`). Cases still in the pipeline pick the block up at their own step. Approving Verified on a blocked account is refused as a second line of defence.
- **Screens:**
  - The case banner is the first element of the main column.
  - Queue: "Blocked account" chip and purple edge. Blocked-data alert rows sort first among alerts.
  - Registry page `/ops/t/<tenant>/blocks`: SUPERVISOR, plus ADMIN and AUDITOR read-only. It has Active and Released tabs, the record form, and a Release form per row.
  - Record form on an ID-fraud case, shown once the handoff is closed.
  - Client portal panel with Active and "Released in the last 90 days" tabs (config `blocks_released_days`). It shows masked accounts, no staff names and no references.
  - The counsel line appears on the form, the registry page and the client panel (AC-62.6).
- **Reference tables:** `investigation_checklist` 0.3.0 adds the three IDENTITY_FRAUD steps. `fraud_keywords` 0.3.0 adds G-a1.

## G-a1 and G-a2
- **G-a1:** eight account-denial regexes in `fraud_keywords.patterns`, each with an ID. A firing is reported as `pattern:<ID>` in the classification's keyword hits.
  - They were written from the four example sentences in `proposed-guards-b2-b4.md`, not from the generator's phrase banks.
  - `tests/test_fraud_patterns.py` has 11 positives and 14 negatives, such as "I never missed a payment" and "I did not open your letter".
  - Known false positive, already in v0.2.0: the phrase "did not authorize" fires on "I did not authorize the card payment to be late". The PM decides whether to narrow it.
- **G-a2:** no draft on any fraud-flavoured or blocked case. Fraud signals are the code table, a keyword, a pattern, the model class, or BLOCKED_ACCOUNT. The pipeline writes `DRAFT_SKIPPED` (rule G-a2) instead. Fraud-routed cases already ended before drafting, so G-a2 changes behaviour for blocked accounts and protects any future path.

## Measurement (fresh T1, seed 20261208, n=1000; never the frozen set)
Offline stand-in, `python -m evals run --tier t1 --set <fresh set>`. The "before" run is main at a984939.

| Measure | Before | After |
|---|---|---|
| B4 fraud routed out | 91 of 150 (60.7%) | **112 of 150 (74.7%)**, one-sided lower bound 68.2% (floor not met) |
| B12 over-escalation on clean | 189 of 300 | 189 of 300 (no new false positives) |
| B14 HIGH flag on clean | 0 of 300 | 0 of 300 |
| B2 false verify | 3 of 690 | 3 of 690 (G-b1 and G-b2 address these) |
| B3 escalation recall | 438 of 440 | 438 of 440 |

**Blind holdout** (`holdout_fraud_v1`, PR #46): 36 fraud letters and 24 hard negatives, written by the PM agent without opening the table. Measure-only: no pattern is changed from its misses. Each letter is classified as an attachment on a payment-history ACDV with the offline stand-in.

| | main | this PR |
|---|---|---|
| Fraud routed out | 17 of 36 (47.2%, lower bound 32.8%) | 19 of 36 (52.8%, lower bound 38.0%) |
| Negatives falsely routed as fraud | 3 of 24 (12.5%, upper bound 29.2%) | 3 of 24 (same) |

Reading: on the generator's distribution, G-a1 lifts B4 by 21 cases. On letters written outside the generator, it adds only 2 of 36. The patterns generalise poorly, as U35 warned. The fraud signal still rests mainly on the model class, and the real-model run is the test that matters. The three false fraud routes are unchanged by this PR; they come from v0.2.0 phrases (PM: keep the asymmetry).

Still owed: a human-written set, from Sriram or practitioners.

## Tests
`tests/test_block_registry.py` (AC-62.1 to 62.6, UX-62.1 to 62.6, G-a2 and a 300-example property test) and `tests/test_fraud_patterns.py`.
