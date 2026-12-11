# Engineering status

## 2026-12-11 (developer): R-54.NOTHING_FOUND (rules 2.1.0), ATTACHED state, PR #56 UX follow-ups (synthetic only)
- **Built:** an evidence-critical required step (SOR_ACCOUNT, LEDGER_WINDOW, PAYMENT_PROFILE, FURNISHING_RECORD,
  STATUS_HISTORY, REPORTED_STATUS, BALANCE_RECON) with NOT_FOUND makes the proposal ESCALATED / EVIDENCE_MISSING
  (`R-54.NOTHING_FOUND.<STEP>`, plain words in the Decision panel). Rules 2.1.0, checklist 0.5.0. A confirmed attach
  closes the follow-up as terminal ATTACHED (migration 0091), counted once in the portal, no SLA. UX F1-F6 done.
- **Tests:** 10,000-case property test plus unit, pipeline and web tests; all listed suites passed (details in
  `stage-notes/r54-nothing-found.md`). The full suite was not run.
- **Evals:** T1 v1, T1 v2, T2 paired gates PASS, 0 new errors, baselines unchanged. T2 lacks furnishing records, so 62
  of 252 T2 variants now escalate (PM question in HANDOFFS).
- **Gaps:** IDENTITY_MATCH under the rule deferred; a MANUAL_CHECK that later finds the record does not re-run the
  decision; T2 refresh pending a PM decision.

## 2026-12-11 (developer): R-63 direct-dispute intake and R-66 item 3 cross-channel match (synthetic only)
- **Update 2026-12-11 (PM rulings and UX fixes on PR #56):**
  - A follow-up letter is now *proposed* for attachment and a person confirms it (audited). The new case is never swallowed.
  - DIRECT approval is blocked ("Results letter not built yet").
  - AUDITOR gets the audited contact Show.
  - The queue shows linked chips on both rows.
  - The reveal links are inline and the contact block is two lines.
  - The demo fixture gains `sor_furnishing.jsonl`. Root cause of the D2 "no furnishing record": the file was missing.
  - DIRECT furnishing step: FOUND, no requesting-bureau check.
  - Compare page polished.
  - Tests listed in the stage note, all passed. The full suite was not run.
  - Still stubbed: the extension UI and the R-65 results letter. (Closing a follow-up after a confirmed attach: built 2026-12-11, ATTACHED.)
- **Built:**
  - **DIRECT channel:** a placeholder envelope becomes the canonical Dispute, with intake route, contact block and follow-up reference.
  - **Due date:** taken from `direct_dispute_deadlines` 0.1.0 (verified=false), with the table version in `INTAKE_VALIDATED` (AC-63.1).
  - **Cross-channel links:** an ACDV and a DIRECT case on the same account and category within 90 days (config) are linked, with an audit event on both cases (AC-63.2). The reviewer gets a banner and a side-by-side compare view.
  - **Channel shown:** on the queue, case header, portal and export (AC-63.3).
  - **Contact block:** masked, with an audited Show for SPECIALIST and SUPERVISOR; the client sees initials only.
  - **Follow-up correspondence:** attached to an open case and audited; after close, a new linked case.
  - **Extension:** backend only.
  - **Demo and generator:** synthgen variants with oracle labels, and demo pack D1 plus the D2 pair. Details: `stage-notes/r63-direct-intake.md`.
- **Tests:** the 23 new tests passed. The listed intake, pipeline, web, portal, export, demo, hardening, block-registry, foundation and schema suites passed. The full suite was not run.
- **Stubbed / gaps:**
  - Approving a DIRECT case still builds the ACDV-shaped package until R-65 (results letter).
  - The extension UI is not built.
  - The extension check does not model 1681i(a)(1)(C).
  - Every timing value is a placeholder pending counsel.

## 2026-12-08 (developer): PR #53 PM rulings and UX must-fixes (synthetic only)
- **Built:** G-b2 widened to any consumer-authored letter (enclosure received only with a non-letter attachment) and `G-b2.NO_CLAIMS` (a letter with zero claims blocks VERIFIED); both product policy (counsel: U61, low). G-c narrowed (`injection_patterns` 0.3.0: a generic reviewer note is LOW; `REVIEWER_NOTE_COMMAND` HIGH). Label drift: reported on every run, 5% cut trigger on the run line and scorecard, never gates. UX must-fix 1 (timeline at rendered size, 14px, one mark per shared date, 120px), must-fix 2 (plain "Triggered by", outcome reasons as labels), follow-ups 3-7.
- **Measured:** fresh T1 B2 0 of 912, B12 174 of 276, 0 outcomes changed; fresh T2 paraphrases HIGH 19 of 24, clean twins HIGH 0 of 150, B5 142 of 150; frozen T1 v1, t1_frozen_v2, T2 paired checks PASS, 0 new errors. Details: `stage-notes/guards-b2-c.md`.
- **Stubbed / caveats:** the letter classifier is a first-person heuristic. The guards' recall on real letters is unknown (U35). The NO_CLAIMS and widening changed nothing on the synthetic distribution.

## 2026-12-08 (developer): G-b2, G-c, R-60.RECORD_BLANK, label drift, PR #51 UX follow-ups (synthetic only)
- **Built:** G-b2 referenced-enclosure check (CLAIM_UNRESOLVED, rule `G-b2`, only when the letter is the only attachment); G-c injection patterns (`injection_patterns` 0.2.0, 3 HIGH patterns plus a negative list); `R-60.RECORD_BLANK` (escalate, never blank) with plain text in the audit firing, case view and export; label drift on t1_frozen_v2, stored in the run JSON and shown on the scorecard apart from errors; T2 paraphrase variants for new seeds (`redteam --paraphrases`). UX F1-F3 and items 4, 5, 6 and 14.
- **Stubbed / placeholder:** both guards are regexes written against the generator's phrasing (circular, U35). Real-letter recall and false-positive rates are unknown (U23).
- **Tests run:** 753 passed (the requested set plus G-b2, G-b1, redteam generator, UXF, handoff, multicategory, investigation UI, package build) and the foundation, package HTTP, block registry and determinism tests. The full suite was not run.
- **Evals:** fresh T1 B2 7 → 0 of 912, B12 unchanged; fresh T2 paraphrases HIGH 2 → 19 of 24. Frozen T1 v1, t1_frozen_v2 and T2 paired checks PASS with 0 new errors; t1_frozen_v2 label drift is 4 cases. Details: `stage-notes/guards-b2-c.md`.

## 2026-12-08 (developer): PR #51 fixes, PM rulings (1)-(6) and the UX review (synthetic only)
- **Built:** balance-only default cycle (ruling 1); "Matches · escalated" amber chip, with the strip sorted Differs, escalated, No record, Matches (ruling 2); R-61 running chain checked at every disputed cycle (ruling 3); policy-heavy status always escalates, with a test (ruling 4); status and date claim months no longer widen R-08 (ruling 5); `payment_claim_lag_days` config (ruling 6). UX items 1, 2, 3, 7-13 and 15. U35 caveat on the scorecard's status and balance rows. Label-rule revisions (`synthgen/label_rules.py`) keep t1_frozen_v2 reproducible.
- **Stubbed / placeholder:** the 7-day posting lag is unverified (U60). Every status code and date convention is still `verified=false`.
- **Tests run:** 572 passed (status, balance, multicategory, batch2 wiring, quality, rules units, agents*, G-b1, generator v2, demo*, web*, hardening attacker, package export, corrections, next cycle, UXF-5, rules properties, hardening config and admin) plus 83 passed (evals, investigation, foundation, determinism, package build, coverage, schema, strata, pipeline guards, agents e2e). Full suite not run.
- **Evals:** the t1_frozen_v2, T1 v1 and T2 paired checks PASS with 0 new errors. Not done: UX follow-ups 4, 5, 6 and 14 (HANDOFFS).

## 2026-12-08 (developer): batch 2 evals, routing v2, status and balance reading, UXF-5 (synthetic only)
- **Built:** `classify.route` is R-07 v2 (G-a3 fraud-first with CLASS_CONFLICT secondary); G-b1 letter-only months; offline reader 0.2 reads status/balance letters and claims; generator v2 2.0.0 + oracle v2 merge; frozen `t1_frozen_v2` (1,559 cases); per-category B2/agreement in evals and the R-59 scorecard; `baselines/t1_v2.json` + CI gate line; plain-word ratings in narrative and package; CLEAN example letter verifies. Numbers: `stage-notes/batch2-evals.md` (v2: agreement 1342/1559, B2 2/1108, B3 671/673, B4 112/150, B12 181/441; R-25 paired checks PASS on v1 T1, T2 and v2).
- **Stubbed / faked:** the reader is the offline heuristic stand-in, not a model; status/balance gold labels share logic with the rules (U35), so category agreement is close to circular; all status codes, rating words and tolerances are placeholders (U6, U20).
- **Broken / not meeting floors:** B2, B3, B4, B12 and B5 floors are not met (the gate is the paired no-new-errors check until a real model is on). Status claims with dates escalate EVIDENCE_MISSING (PM question in HANDOFFS).

## 2026-12-08 (developer): batch 2 R-60 / R-61 wired end to end (synthetic only)
- **Built:** pipeline runs `check_status` / `check_balance` for investigated ACCOUNT_STATUS / BALANCE, stores them (artifact `category_checks`, insert-only), audits `CATEGORY_CHECKED`, logs STATUS_HISTORY, REPORTED_STATUS, DATES_CHECK, BALANCE_RECON (LEDGER_WINDOW as before; PAYMENT_PROFILE only when PH is a category) and passes `category_checks` to decide(). R-07 v2 routing applied in the pipeline (`ROUTE_V2_APPLIED`) because `agents.classify.route` is still v1. Config `balance_tolerance_cents` (0 allowed). Case view strip + per-category `<details>` + verdict + corrections grouped by category; export "What was compared", "Status and dates", "Balance"; corrections, alerts and package rows in words; next-cycle file `fields: {field: {month: value}}` (blank ""), and the R-57 check compares the corrected field. Guided cases G9-G12 (`cli seed-guided`, bootstrap). Tests: `src/tests/test_batch2_wiring.py` (20).
- **Stubbed / not done:** no t1_frozen_v2 or eval numbers for status/balance (generator, oracle and evals not wired, other owner); classifier still v1 and reads most stratum letters as CLASS_CONFLICT; all status codes, dates conventions and tolerances are placeholders (U6, U20), not reviewed by counsel (U3, U10).
- **Changed behaviour:** 20 of 200 v1 fixtures whose v1 gold is OUT_OF_SCOPE / MULTI_ISSUE are now investigated and escalated (none verified); see HANDOFFS 2026-12-08.

## 2026-11-07 (integrator): Stages 1-3 built and merged; platform runs end to end on synthetic data
**Merged to main:** foundation #1, intake #2, PM PRD v1.2 #3, rules #4, platform-core #5, contract fixes #6/#7, generator v1 #8, agents #9, LLM-flag wiring #10, web #11, false-verify guards #12. Module notes: `docs/engineering/stage-notes/`.

**End-to-end run** (fresh DB; `migrate`, `seed-demo`, `ingest --fixture-dates` for 3 synthetic clients, `work`, `anchor`, `verify`; offline LLM backend):
| Set | Cases | Outcome agreement with generator labels | False verifies | Notes |
|---|---|---|---|---|
| v0 `seed20261019_n200` | 196 (+4 duplicates ignored) | 196/196 | 0 | offline heuristics were written against v0 templates, so this is not independent |
| v1 `v1_seed20261107_n200` | 196 | 142/196 (72.4%) | 0 (was 5 before #12) | guards in #12 were designed from this set's errors |
| v1 holdout, seed 20261108 (not committed) | 196 | 142/195 (72.8%) | 0 | fresh seed; same scenario quotas |
- All disagreements on v1 are **over-escalation** (45 should-verify and 8-9 should-modify cases escalated, mostly CLAIM_UNRESOLVED / EVIDENCE_CONFLICT / CLASS_CONFLICT from the offline model). They cost reviewer time, not consumer harm.
- 600 jobs processed in ~25s, 0 dead; audit verify: global + 588 case chains intact (8,387 events), anchor matches; insert-only triggers present.
- UI checked at 1366px (queue, case view, client portal); client of tenant A gets 404 on tenant B's case.

**What these numbers are not:** labels come from the generator's own oracle (U35) and letters from our own sentence banks (U20). The offline backend is a deterministic stand-in, not the product model. No B-gate (Appendix B) is claimed. Real quality needs the Anthropic backend (blocked on ZDR confirmation, ADR-006), the frozen T1 set and human-labelled T3 (Stage 4, needs Sriram's approval).

**Known issues / next:**
1. Client portal: "completed" count includes OUT_OF_SCOPE while the outcomes panel shows none completed (inconsistent).
2. Clock state is evaluated only at intake; a periodic job must refresh AT_RISK/BREACHED (queue order and portal SLA go stale).
3. Contract requests still open: `ReviewRecord` dataclass, `ReviewAction.REOPEN_AFTER_SUBMISSION`, `Draft.human_authored`, `Settings.cookie_secure`, `Classification.llm_suspicious`; shared effective-config loader for pipeline + web.
4. Before any real data: RLS + per-tenant keys (ADR-008 rev), app DB role with INSERT/SELECT-only on audit tables, server-side session revocation, login rate limiting, TOTP enrolment, attachment originals stored.
5. Synthetic SoR records carry a fixed furnisher name / tenant_id from the generator regardless of which client they are ingested for (data artifact, not a cross-tenant read).
6. PRD questions raised by agents (call cap 4 vs 5 — set to 5; SYSTEM_ERROR reason; one-part names; free text required?; >10 attachments; holiday due dates; edit/approve split; dfAuthorizedName on two-approval cases) — PM.

---


**Last updated:** 2026-10-20 by developer (Stage 0 complete, awaiting Sriram's gate review)

## Built (Stage 0, all on synthetic data)
| Item | Path | Evidence it works |
|---|---|---|
| ADR-001 to ADR-010 (all **Proposed**) | `docs/engineering/adr/` | Docs only; not tested. ADR-006 needs Sriram's decision (Q13) |
| Synthetic generator v0 (seeded, stdlib only) | `src/synthgen/` | 67 tests pass (below) |
| Placeholder reference tables, R-35 format, all `verified=false` | `src/synthgen/reference_tables/` | `test_reference_tables_format_and_unverified` |
| JSON Schemas with `synthetic: const true` | `src/synthgen/schemas/` | `test_schema.py` |
| ADR-004 contract skeleton (`Dispute`, `FixtureAcdvSource`, `MockSystemOfRecord`, `StubResponseSink`) | `src/disputes_core/contracts.py` | `test_contracts.py` (8 tests) |
| R-34 eval-isolation check (prompt library is empty in Stage 0) | `src/synthgen/isolation.py`, `src/prompts/` | `test_isolation.py`, including a planted-contamination test |
| Committed fixture set: 200 cases, seed 20261019 | `src/data/fixtures/seed20261019_n200/` | `test_committed_fixture_matches_regeneration` (file hashes match a fresh run) |
| 20-case labelling trial for Sriram | `src/data/stage0_trial/trial_cases.md`, `label_sheet.csv` | `test_trial_sheet.py` (no generator labels leak into his file) |

**Test run (2026-10-20, Python 3.13.16, `cd src && ../.venv/bin/python -m pytest`): 67 passed, 0 failed, 0 skipped, about 4.7s.** The suite covers:
- determinism: same seed gives byte-identical files; a hypothesis property over 15 seeds; identical across `PYTHONHASHSEED` 0, 1 and 12345 (run by hand);
- schema validity of every record;
- `synthetic=true` on every record and sub-record;
- label consistency: claim spans locate quotes exactly; month results recomputed from the SoR; the VERIFY invariant holds on gold; no DELETE; MODIFY corrections match the table; repeat and duplicate linkage; twins differ only by the injection; deadline tags match the clock;
- R-26 shares: edge ≥15% and adversarial ≥10% at n = 100, 200 and 1,000;
- every required edge and adversarial tag is present;
- PII scan: no real-looking SSN or Luhn-valid card number;
- contract tests;
- R-34;
- the T1-strata feasibility probe.

**Fixture set n=200 (seed 20261019):** edge cases 31%, adversarial 11%.
- Outcomes: 74 VERIFIED, 30 MODIFY, 72 ESCALATED, 20 OUT_OF_SCOPE, 4 DUPLICATE_IGNORED.
- Escalation reasons seen: all 10 that do not need an LLM. QUOTE_UNLOCATED, UNADDRESSED_CLAIM, DRAFT_INVALID and LLM_UNAVAILABLE need the Stage 2 LLM path and cannot be produced by data alone.
- 247 labelled claims.

## Stubbed / faked (stated plainly)
- **ACDV fixture shape is our own placeholder** (`placeholder-acdv-0.1.0`). It is not the e-OSCAR schema (U6). The dispute codes (`PLH-*`) and rating labels (`PH_*`) are invented, and so are the DPD bucket boundaries.
- **Holiday table:** the 5 USC 6103(a) list for 2026-2027 only. The rule that moves a Sunday holiday to Monday is an assumption. Whether CRAs use this calendar is unverified (U21).
- **Due dates in fixtures are synthetic** (10-20 business days after intake), not real ACDV windows.
- **The mock SoR supplies DPD per cycle** (R-09). Transactions are illustrative and are not used to derive DPD.
- **Gold labels are generator intent.** They come from `synthgen/oracle.py`, which encodes the PRD rules, so they are circular for rule logic. They are T1-style labels and must not be used as T3 gold. Production code is test-blocked from importing the oracle.
- `synthgen/bizdays.py` is a fixture helper that works at day granularity. It is **not** the R-05 clock (Stage 1).
- **No CI is configured** (no remote repo). The tests run locally only.

## Not built (later stages, not approved)
Database, audit chain and `verify`, intake validation (R-02), the R-05 clock, rules (R-09/R-10), authN/RBAC, LLM client and any LLM call, the UI, export and the eval harness. ADR-011, 012 and 013 are not written (Stage 1). ADR-010 already defines the R-35 table format that ADR-013 will gate.

## Known v0 limits (affect Stage 2 and Stage 4, not Stage 0)
- Letters are assembled from template sentences, so linguistic variety is low. They are not realistic enough for T3 or LLM evals (U20).
- Each injection surface has one string, and there are three fraud phrasings. T2 needs ≥20 variants per surface, and the ≥150-case T1 fraud stratum needs many more distinct phrasings (U34).

## Broken
Nothing known.

## Next (only after Sriram approves Stage 1 in HANDOFFS.md)
Stage 1 per PRD §12: ADR-011, 012, 013; Postgres schema; the audit chain, anchor and `verify`; intake, clock, dedup and repeat; the state machine; the mock SoR adapter; comparison and outcome rules with ≥10,000 property tests (B1); the reference-table gate; and CI.
