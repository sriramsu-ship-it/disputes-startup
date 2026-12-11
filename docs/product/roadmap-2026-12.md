# Roadmap and gap analysis: what banks need from a furnisher disputes platform

**Date:** 2026-12-06  **Owner:** product-manager  **Status:** Batch order DECIDED by Sriram 2026-12-06: defensibility loop first (DECISIONS.md). Later batches remain PROPOSED.
**Inputs:** `docs/research/bank-buyer-needs-brief.md` (BBN, 2026-12-06), PRD v1.3 (`prd-mvp-v0.md`), `managed-service-model.md`, `docs/engineering/STATUS.md` and stage notes, code on `main` at PR #19.
**Labels:** [F] sourced fact (grade, BBN source id), [A] assumption with a test, [O] opinion.
**Constraints that still hold:** synthetic data only; offline stand-in model until ZDR (ADR-006); 100% human approval; never auto-send; no compliance claims (R-51). Every new reference table follows R-35 (`verified=false` until a primary source is logged). Nothing here is legal advice; items marked (counsel) need FCRA counsel.

## 1. Bottom line
1. **Coverage is the largest gap.** We investigate only ACDV payment-history disputes. The best primary data puts "not mine" at 33% of disputes, "tradeline inaccurate" (status, payment history, dates) at 15%, balance ~4% [F, A but 2011, BBN S1]. We probably work **well under a quarter** of a bank's queue [A, U56].
2. **But a bank buys defensibility first**, and the record we produce must show *what was checked*, not just what was decided (*Suluki*, 2d Cir. 2025 [F, B, S2]; SH 37 cites furnishers that "reviewed only their own systems of record" [F, A, S3]).
3. **Exam findings sit in the loop after the answer**, which we do not build: propagating corrections to every CRA, not refurnishing corrected, deleted or blocked data, 1022.42 procedures, root cause [F, A, S3; SH 32].
4. **Rivals now claim AI and audit trails** (Bridgeforce AI Resolution Engine in pilot; Bloom Credit with propagation and SOC 2 Type II [F, A own pages, S6-S7]). Our edge has to be **evidence-level citations plus measured, published quality**.
5. **Recommended order [O]:** batch 1 closes the defensibility loop (investigation log, correction propagation and next-cycle check, quality scorecard), batch 2 adds account status, balance and an identity-theft block workflow, batch 3 direct disputes, batch 4 non-fraud ownership and mass-dispute detection, batch 5 assurance and analytics. Reason: new categories cannot go live without the correction loop, and the loop is what examiners and plaintiffs test.

**Confidence:** medium. High on the regulatory duties (A). Low on category mix and direct-dispute share (2006-2011 data). **What would change the order:** design-partner dispute-code counts showing payment history + status + balance above ~50% of volume (move batch 2 first), or a prospect saying direct disputes are their main pain (move batch 3 first).

## 2. Gap analysis: bank needs vs what is built
Status: **Built** (on `main`, tested on synthetic data), **Partial**, **Missing**. Need type: **TS** table stakes, **D** differentiator, **G** gate to buy.
| # | What a bank needs | Type | Evidence | Status today | Gap |
|---|---|---|---|---|---|
| N1 | Receive and respond to ACDVs inside the CRA deadline | TS | BBN Q5; 623(b)(2) [A] | **Partial.** Fixture intake with placeholder schema, R-05 clocks with refresh and BREACHED escalation, stub response package. No e-OSCAR | Real e-OSCAR integration needs a sponsor (U2, U42). Not buildable in Phase 1 |
| N2 | Investigate the common categories | TS | BBN Q1 [A dated] | **Partial.** Payment history only; other categories route OUT_OF_SCOPE or escalate | Account status, balance, non-fraud ownership (batches 2, 4) |
| N3 | Record of *what was checked* (sources, results, gaps), per case, exportable | D | *Suluki* [B]; SH 37 §2.2.2 [A] | **Partial.** Evidence list with hashes, month comparison, claim map, rule IDs. No explicit step log; "sources checked but nothing found" is not recorded | **R-54** investigation log (batch 1) |
| N4 | "Cannot verify" never becomes VERIFY or an automatic DELETE | TS | SH 37 §2.2.2 [A] | **Built.** NO_DATA → EVIDENCE_MISSING escalation; rules never propose DELETE; B1 property tests | Extend to new categories |
| N5 | Correct the furnisher's own records and notify **every** CRA furnished, not only the one that sent the ACDV | TS | 623(b)(1)(D)-(E) [A]; SH 32 [A]; Bloom claims it [A] | **Missing.** The package carries corrected values for the sending CRA only; no per-CRA furnishing record | **R-55, R-56** (batch 1) |
| N6 | Corrected, deleted or blocked data is not refurnished in later cycles | D | SH 37 §2.2.1, §2.2.3 (errors persisting >1 year) [A] | **Missing** | **R-57** next-cycle check (batch 1); block registry R-62 (batch 2) |
| N7 | Identity-theft disputes: compliant handoff, 605B block, no refurnishing | TS | 623(a)(6) [A]; SH 37 §2.2.1 [A] | **Partial.** ID_FRAUD_SUSPECTED routes first and hands off to the client automatically; no block registry | **R-62** (batch 2) |
| N8 | Direct disputes (Reg V 1022.43): sufficiency check limited to (d), 5-business-day frivolous notice with reasons, results letter, notify CRAs, cross-channel duplicate match, dispute flag while open | TS for banks | 1022.43 [A, S18]; 623(a)(3) [A, S19]; SH 37 §2.2.3 | **Missing** (PRD fallback channel only) | **R-63 to R-66** (batch 3) |
| N9 | Mass, templated, credit-repair and multi-item disputes detected | D | 611(e) report Dec 2026: 6.6 items per complaint, "credit washing" [A, S12] | **Partial.** Repeat and duplicate detection by account + category | **R-68** (batch 4) |
| N10 | Measured AI quality a buyer can read | D | BBN rec. 6; rivals claim AI [A] | **Missing.** Stage 4 harness approved 2026-11-14, not merged | Finish Stage 4 (R-25) + **R-59** scorecard (batch 1) |
| N11 | QA program, analyst metrics | TS for a service | SH 37 §2.2.3 (QA missing from procedures) [A]; memo §4 | **Missing.** R-44 and R-45 specified, not built | Batch 5 |
| N12 | Root-cause / systemic-issue analytics; Metro 2 reject monitoring | D | PMG/CDIA 2025: 50% name root cause a top challenge [C/B, S20]; SH 37 (rejected files missed) [A] | **Missing.** Portal has counts and SLA only | **R-69, R-70** (batch 5) |
| N13 | Written 1022.42 policies and procedures that match what the tool does | TS | 1022.42 and App. E [A]; SH 37 | **Missing** | Policy pack template (batch 5; counsel) |
| N14 | Vendor admission: SOC 2 Type II, SSO/MFA, tenant isolation, US data location, subprocessor (LLM) approval, examiner access, BCP, exit/data return | G | 2023 interagency TPRM guidance [A, S5] | **Partial.** MFA, lockout, server-side sessions, app-level tenant isolation, audit chain, per-case export. No SSO, no RLS/per-tenant keys, no SOC 2 | Founder track (§5). SSO and RLS before any pilot |
| N15 | AI governance pack (intended use, human in the loop, evals, change control) | D | New MRM guidance excludes GenAI, so banks ask ad hoc [B, S4] | **Partial.** ADR-005/006, R-30 pinning, eval design | Assemble from R-59 + ADRs (founder track) |
| N16 | Client visibility: status, SLA, exports | TS for a service | memo; U48 | **Built** (R-39 to R-42, R-53) | Add corrections status (R-56) |

## 3. Roadmap
| Batch | Theme | Requirements | UI? | Why now | Depends on |
|---|---|---|---|---|---|
| **0 (finish, approved)** | Level 1 leftovers | R-49 guided pack G1-G8; Stage 4 harness, frozen T1, T3 labelling tool (R-25, Appendix B) | Yes (guided pack is data; T3 tool has UI) | Already approved 2026-11-14; R-59 needs the harness | none |
| **1** | Defensibility loop | **R-54** investigation log; **R-55** furnishing record per CRA; **R-56** correction propagation and tracker; **R-57** next-cycle consistency check; **R-59** quality scorecard | Yes: case view, queue, portal, scorecard page | N3, N5, N6, N10: exam findings, *Suluki*, rival parity | Batch 0 harness for R-59 |
| **2** | Coverage I | **R-60** account status investigation; **R-61** balance investigation; **R-62** identity-theft block registry and handoff (605B, 623(a)(6)) | Yes | N2, N7. Roughly doubles the investigable share [A, U56] | R-54 (step checklist per category), R-57 (block suppression) |
| **3** | Direct disputes | **R-63** direct-dispute intake (mail/portal letters to a canonical `Dispute`); **R-64** 1022.43(d) sufficiency and frivolous determination with 5-business-day notice; **R-65** results letter and CRA notification; **R-66** dispute flag set/clear (623(a)(3)) and cross-channel duplicate match | Yes | N8. Channel-agnostic contract already exists (ADR-004) | R-56 (CRA notification) |
| **4** | Coverage II | **R-67** non-fraud ownership ("not mine", mixed file) with identity-match evidence; **R-68** mass/template/CRO dispute detection | Yes | N2 (largest code group), N9 | R-62, R-66 |
| **5** | Assurance and analytics | R-44 QA sampling; R-45 analyst metrics; **R-69** root-cause analytics; **R-70** Metro 2 reject and furnishing-error monitoring (synthetic); 1022.42 policy pack template | Yes | N11-N13 | Batches 1-3 |
| **Founder track (not code)** | Vendor admission | Vendor-risk pack (subprocessors, data flow, SOC 2 plan, AI governance summary from R-59), SOC 2 readiness quotes, ZDR confirmation, counsel | No | N14, N15 gate every bank | Sriram decisions (D9, ADR-006, counsel) |

Batches 2-5 get full specs when the batch before them is in review.

**Draft R-54 required steps for batch 2 categories (PM, 2026-12-06; added to `investigation_checklist.json` only when that category's investigation ships; all `verified=false`, practitioner check U20):**
| Category | Required step types (beyond ACDV_FIELDS, ATTACHMENT, SOR_ACCOUNT, NOTES_STRUCTURED, NOTES_FREE_TEXT, PRIOR_DISPUTES, CLAIM_EXTRACTION if letter or free text, FURNISHING_RECORD once R-55 ships) |
|---|---|
| ACCOUNT_STATUS (R-60) | STATUS_HISTORY (status changes with dates over the disputed period: open, closed, paid, charged off, transferred), REPORTED_STATUS (status and compliance-condition code as last furnished), DATES_CHECK (date opened, closed, DOFD as furnished vs SoR) |
| BALANCE (R-61) | LEDGER_WINDOW (postings from the reported balance date back to the last agreed balance), BALANCE_RECON (reported balance vs SoR balance at the reported date, with each difference itemised) |
| IDENTITY_FRAUD (R-62, handoff, no approve path) | Required before the handoff is recorded: BLOCK_REGISTRY (existing 605B block or ID-theft report on file), RED_FLAGS (identity-match fields: name, address, SSN last 4, DOB vs SoR), ACCOUNT_OPENING (application channel and date), with the handoff itself as the last step. *Suluki* credited exactly these checks |
| MULTI_ISSUE | Union of the required steps of every category in the set |
PAYMENT_HISTORY adds FURNISHING_RECORD when R-55 ships (AC-55.3). IDs R-60 to R-70 are reserved; R-58 is unused (the dispute flag moved to R-66 with direct disputes).

## 4. Batch 1 specs (DONE 2026-12-06: PRs #28, #30, #34, #35, #37, #38)
All synthetic. All new tables `verified=false` with `source`. All new events go through the audit chain (R-21) with `tenant_id` (R-37). Client-visible text passes the R-51 claim-safe scan. UI items get a design note and UI acceptance criteria from the UX designer before build; the functional criteria below are the contract.

### R-54 Investigation log ("what was checked")
**Problem.** A reasonable investigation is judged on the documented steps (*Suluki*); SH 37 cites responses that checked only one source. Today the record shows evidence found, not the steps tried, so a source checked with nothing found is invisible.
**Requirement.**
1. Each case has an ordered **investigation log**: steps `{step_id, seq, step_type, source, action, result, evidence_ids[], detail, actor (SYSTEM or user id), at}`. `result` ∈ {FOUND, NOT_FOUND, MATCH, MISMATCH, CONFLICT, UNAVAILABLE, NOT_APPLICABLE}.
2. The pipeline writes a step for every source it consults: ACDV fields; each attachment (extracted, unreadable); SoR account lookup; ledger window; reported payment profile; structured notes; free-text notes; prior and repeat disputes; claim extraction; each claim mapping; rule evaluation (rule ID and version). A lookup that returns nothing is a NOT_FOUND step, never an omitted one.
3. A versioned **required-steps table** per category (`investigation_checklist.json`, R-35 format) lists the step types a case must have before APPROVE. Payment history v1: ACDV, every attachment, SoR account, ledger window, payment profile, notes, prior disputes, claims (if any attachment or free text).
4. APPROVE is blocked while any required step is missing or UNAVAILABLE, unless a human adds a **manual step** (step_type MANUAL_CHECK, source from a closed list {CLIENT_SERVICING, CLIENT_COLLECTIONS, DOCUMENT_REQUEST, OTHER}, result, text ≥10 characters, optional evidence upload per R-33). A missing required step never lets the rules propose VERIFY (existing EVIDENCE_MISSING behaviour holds).
5. Shown in the `/ops` case view as a checklist above the decision, in the R-22 export as section "Investigation steps" right after the case summary, and in the client copy (masked per R-27/R-41).
6. Every step is an audit event; manual steps are review artifacts with the user and role.
7. **Rulings on the UX questions (PM, 2026-12-06; design note `docs/ux/r54-investigation-log-design-note.md`, UI criteria UX-54.1 to UX-54.11 are part of this spec):**
   - A MANUAL_CHECK carries `covers_step_type` (nullable). A required step counts as recorded only when a system step of that type exists or a MANUAL_CHECK with that `covers_step_type` exists. A manual step with null `covers_step_type` is recorded but clears no blocker.
   - A manual step with result NOT_FOUND or UNAVAILABLE clears the *missing-step* blocker (the check was done and recorded), and the rules re-run; it can never turn an EVIDENCE_MISSING escalation into a VERIFY proposal.
   - A required step that cannot apply (e.g. "every attachment" with no attachments) is written by the system as NOT_APPLICABLE with a detail line ("no attachments") and counts as recorded.
   - Only SPECIALIST and SUPERVISOR may add manual steps; ADMIN, AUDITOR and CLIENT_VIEWER get 403 (audited).

**Acceptance criteria.**
- AC-54.1 On every T1 fixture case that reaches DRAFT_READY, the log contains every required step for its category; a test fails if any is absent.
- AC-54.2 A fixture where the SoR account lookup returns nothing yields a NOT_FOUND step and ESCALATED / EVIDENCE_MISSING; no VERIFY.
- AC-54.3 APPROVE on a case with a missing required step returns an error naming the step; after a SPECIALIST adds a MANUAL_CHECK step with valid fields, APPROVE succeeds, and both actions are audit events.
- AC-54.4 The rendered export of a sampled case lists the steps in order with result and evidence IDs; G5 test extended so a reader can answer "which sources were checked and what did each show" from the export alone.
- AC-54.5 Removing a step type from the checklist table is an audited ADMIN config change with two approvals (R-18 Q23); the table carries `verified=false` and the app refuses non-synthetic mode (R-35).
- AC-54.6 `audit verify` passes after a full fixture run; step events carry `tenant_id`.
- AC-54.7 A MANUAL_CHECK with `covers_step_type` = the missing type clears that blocker; one with null or another type does not (test both).

### R-55 Furnishing record per CRA (mock SoR)
**Problem.** Propagation needs to know which CRAs the furnisher reports each account to and what it last sent each one.
**Requirement.** Extend the synthetic SoR: per account, `furnished_to[]` ⊆ {EQUIFAX, EXPERIAN, TRANSUNION} (synthetic labels; generator mix config, default 70% all three, 20% two, 10% one) and per CRA per cycle the values last furnished (rating, balance, status, compliance condition code placeholder). Exposed through the `SystemOfRecord` contract (`get_furnishing(account_number)`), contract-tested. Fixtures regenerate deterministically; schema `synthetic: const true` holds.
**Acceptance criteria.**
- AC-55.1 Same seed → byte-identical fixtures (existing determinism test extended).
- AC-55.2 Every account has ≥1 CRA; the ACDV's sending CRA is always in `furnished_to`.
- AC-55.3 The furnishing record is an evidence item (hash, retrieval time) and an investigation step (R-54).

### R-56 Correction propagation and correction tracker
**Problem.** A MODIFY or DELETE must correct the furnisher's records and reach every CRA it furnished (623(b)(1)(D)-(E); SH 32 found furnishers not correcting promptly). Today only the sending CRA's package carries the correction.
**Requirement.**
1. On final approval of MODIFY or DELETE, create one **Correction** per CRA in `furnished_to`: for the sending CRA, `channel=ACDV_RESPONSE` (the existing package); for every other CRA, `channel=AUD_STUB`, a placeholder AUD record (schema `placeholder-aud-0.1`, `schema_status=placeholder`, never sent) with the same corrected values. Plus one `SOR_UPDATE_INSTRUCTION` record for the client's system of record (what to change, which months, effective cycle).
2. Correction states: GENERATED → CONFIRMED_NEXT_CYCLE or MISMATCH_NEXT_CYCLE (R-57); CANCELLED only with a supervisor reason (≥10 characters) if the case is reopened. Each transition is audited.
3. VERIFY creates no correction. A reopened case (REOPEN_AFTER_SUBMISSION) cancels open corrections and the new approval creates new ones (version linked).
4. Case view: a **Corrections** panel listing each CRA, channel, values, state. Queue: filter "Corrections not confirmed". Client portal: per case "Corrections: N bureaus, M confirmed" and a portal-level count of unconfirmed corrections older than one cycle; the client export lists them.
5. The response package and AUD stubs keep the R-47 banner and "NOT SENT" heading (R-53).
6. **Clarifications (PM, 2026-12-06, after PR #35):** "unconfirmed older than one cycle" = the correction's expected next-cycle date has passed without CONFIRMED_NEXT_CYCLE. CRA labels are synthetic (SYNTH-CRA-1..3) via the `cra_labels` table (`verified=false`). If no furnishing record exists, only the sending CRA is corrected and the case, panel and export must say so visibly ("Other bureaus unknown: furnishing record missing").

**Acceptance criteria.**
- AC-56.1 For every approved MODIFY in the T1 run, corrections exist for exactly the CRAs in `furnished_to`, values equal the approved corrected values, and the SoR instruction lists the same months.
- AC-56.2 VERIFY and OUT_OF_SCOPE cases have zero corrections.
- AC-56.3 Reopen then re-approve: old corrections CANCELLED with reason, new ones linked to package v2; `audit verify` passes.
- AC-56.4 A CLIENT_VIEWER sees corrections for own-tenant cases only; another tenant's case ID returns 404 (R-37).
- AC-56.5 R-51 scan passes on all new templates; no string says "sent", "reported to" or "submitted to" without "(not sent)".

### R-57 Next-cycle consistency check
**Problem.** Errors persisted over a year at furnishers, and blocked data was refurnished (SH 37). A correction is only real if the next furnishing cycle carries it.
**Requirement.**
1. The generator emits a synthetic **next-cycle furnishing file** per tenant (per CRA, per account, the values the client would furnish next), with a configurable regression rate (default 10%) where a corrected value reverts or a deleted account reappears.
2. `cli check-cycle --tenant T --file F` (and a worker job) compares each GENERATED correction with the file: matching → CONFIRMED_NEXT_CYCLE; reverted, missing or reappearing → MISMATCH_NEXT_CYCLE plus a **re-reporting alert** in the supervisor queue (sorted after ID fraud and BREACHED), with the account, CRA, field, expected and found values.
3. Accounts with an open dispute and no correction are not alerted (out of scope until R-66).
4. Each comparison writes an audit event with the file hash. The check is deterministic.

**Acceptance criteria.**
- AC-57.1 On a generated file with k injected regressions, the check flags exactly those k (no false alerts on clean corrections), across 3 seeds.
- AC-57.2 A deleted account present in the next file → MISMATCH_NEXT_CYCLE.
- AC-57.3 Re-running the same file is idempotent (no duplicate alerts or events beyond one "re-checked" event).
- AC-57.4 The client portal shows the unconfirmed and mismatched counts for its tenant only.

**UX and rulings for R-56/R-57 (PM, 2026-12-06).** Design note `docs/ux/r56-r57-r59-design-notes.md`; UX-56.1 to 56.6 and UX-57.1 to 57.5 are part of these specs. (1) The SoR instruction's effective cycle is computed at approval: the account's first cycle date after the approval time from the synthetic SoR cycle schedule, shown as "next cycle (expected <date>)". (2) A re-reporting alert has supervisor actions: **Acknowledge** (note ≥10 characters) and **Raise with client**, which creates an open client item shown in the portal's "Needs your action" list with account (masked), CRA, field, expected and found values. Both are audited. The alert closes only when a later cycle check confirms the correction; acknowledging does not close it.

### R-59 Quality scorecard
**Problem.** "AI" and "audit trail" are now claimed by rivals; measured quality is our differentiator, and banks will ask AI-governance questions ad hoc (MRM guidance excludes GenAI).
**Requirement.**
1. Built from stored Stage 4 runs (R-25): a page `/ops/quality` (SUPERVISOR, ADMIN, AUDITOR) and a one-page PDF showing, for the latest frozen run: dataset IDs and sizes, model ID and prompt hashes, rules version, date; B2 false-verify rate, B3/B4 escalation and fraud recall, B5 red-team pass, B7 unsupported-sentence rate, B12 over-escalation, each with the exact 95% interval and its floor and pass/fail; trend over the last 5 runs.
2. Fixed caveat block, always shown: "Synthetic data. Offline stand-in model, not the production model. No claim about real disputes." Model-dependent rows are labelled "stand-in" while the backend is offline.
3. No client access in batch 1 (a client-facing version is a founder decision with counsel; it becomes part of the vendor-risk pack).

**Acceptance criteria.**
- AC-59.1 Every figure on the page equals the stored run's value (test compares rendered numbers with the run record).
- AC-59.2 With no completed run, the page says so and shows no numbers.
- AC-59.3 The caveat block is present on page and PDF (test); R-51 scan passes.
- AC-59.4 CLIENT_VIEWER gets 403 (audited).
- UX-59.1 to 59.6 (`docs/ux/r56-r57-r59-design-notes.md`) are part of this spec. Ruling: floors are stored with each run and the page shows the floor as it stood for that run.

### UX fixes from the UI audit (batch 0, small; UX canvas https://claude.ai/artifact/U9PUZvmtecBuzm9uscKvaz)
| ID | Issue | Ruling | Acceptance |
|---|---|---|---|
| UXF-1 | Finding chips colour "Contradicted" green and "Supported" red | Bug. Use the mapping and words in `docs/ux/uxf-chips-and-escalated-copy.md` | Template test: each finding value renders its label text; mapping matches the UX note |
| UXF-2 | Specialists hit "No actions are available" on ESCALATED cases (64% of cases on the offline stand-in) | Supervisor-only resolution stays (R-17, §6.1 Q10). The page must say why and what happens next: "Escalated: <reasons>. A supervisor decides the next step." and let the specialist add a note or a manual step (R-54). Copy per `docs/ux/uxf-chips-and-escalated-copy.md`. The 64% is the known over-escalation of the offline model (STATUS, B12), not a UI fix | Specialist on an escalated case sees the reasons, the next-step line and the note/manual-step form; no empty action area |
| UXF-3 | Client portal lacks the "Needs your action" list (R-42) and the period selector (R-40); the R-42 handoff itself is not built (guided case G3 shows as escalated, developer 2026-12-06) | Spec gaps against R-40/R-42; build the handoff (automatic on ID_FRAUD_SUSPECTED, supervisor-initiated with the closed reason list) and both portal pieces | R-40 period selector (default current month) changes every count; open handoffs listed first with reason and CRA due date |
| UXF-4 | Full account number shown in the /ops case view while the queue masks it | **PM ruling:** mask to last 4 everywhere in /ops by default; SPECIALIST and SUPERVISOR can reveal the full number on a case with one click, which writes a CASE_FIELD_REVEALED audit event (UI: masked number with a "Show" button beside it; re-masked on the next page load; history line "Account number shown"); AUDITOR reveal is audited the same way; CLIENT_VIEWER never sees it unmasked (R-41). Data minimisation; not a legal determination | Default render masked (test); reveal writes the event; client views never contain the full number |

### Eval CI ruling (PM, 2026-12-06, within R-25)
Stage 4 (PR #26) shows the offline stand-in failing B2 (7/690), B3, B4 (100/150), B5 (119/126) and B12 (61.7%) on the fresh frozen T1/T2 (`docs/engineering/stage-notes/evals.md`). CI gates on R-25's **paired no-new-errors** check against the stored stand-in baselines (T1, T2) plus T0 property tests; absolute floors are reported on every run and gate only once the real model is on. No tuning of the stand-in to frozen sets. Developer to propose deterministic guards for the fraud keyword misses (B4) and letter-only months (B2), measured on a newly generated T1.

## 4b. Batch 2 specs: coverage I (account status, balance, identity-theft blocks)
**Status:** released 2026-12-06 (Sriram's batch order: new dispute types in batch 2). Synthetic only. Every new table `verified=false` with `source`; rules are versioned (rules 2.0.0); no requirement here may propose DELETE (unchanged R-10 policy) or relax any batch 1 control. Required investigation steps per category are in §3 ("Draft R-54 required steps") and become checklist entries with each item.

**Shared changes (apply to R-60 and R-61):**
- **Routing (R-07 v2):** a category set that is non-empty and ⊆ {PAYMENT_HISTORY, ACCOUNT_STATUS, BALANCE} → INVESTIGATING, with every category's checks run in one case. IDENTITY_FRAUD anywhere still routes first (R-07 rule 1). Any other combination → MULTI_ISSUE as today. Reason: real ACDVs often dispute several tradeline fields together [A, U56].
- **Outcome precedence across categories:** any escalation in any category > MODIFY > VERIFY. One MODIFY carries all corrected fields. B1-style property tests (≥10,000 generated cases) prove VERIFY is impossible while any compared field is MISMATCH or NO_DATA in any category.
- **Generator and evals:** the generator emits status and balance disputes with oracle labels, edge and adversarial strata as R-26. Extend T1 to a **new frozen set (t1_frozen_v2)** with ≥150 should-not-verify cases per new category; floors B2-B4 apply to the whole set and are also reported per category on the R-59 scorecard. The v1 baseline is kept for regression.
- **Corrections:** a MODIFY of any field flows through R-56 and R-57 unchanged (per-CRA corrections, next-cycle check of every corrected field).

### R-60 Account status investigation
**Requirement.**
1. SoR gains a status history per account: status values from a placeholder table `account_status_map.json` {CURRENT, DELINQUENT, CLOSED_BY_CONSUMER, CLOSED_BY_GRANTOR, PAID_IN_FULL, SETTLED, CHARGED_OFF, TRANSFERRED_OR_SOLD} with effective dates; plus date opened, date closed, date of first delinquency (DOFD) and date paid. The furnishing record (R-55) carries the status, dates and compliance-condition placeholder as furnished per CRA per cycle.
2. Compare for the disputed period, field by field: reported status vs SoR status as of the reported cycle; each reported date vs SoR date. Result per field: MATCH, MISMATCH or NO_DATA.
3. Outcome rules (deterministic): any NO_DATA → EVIDENCE_MISSING. **Any DOFD mismatch → ESCALATED / EVIDENCE_CONFLICT, never MODIFY** (DOFD drives how long an item stays reportable; high harm either way; counsel). A SETTLED, CHARGED_OFF→PAID, TRANSFERRED_OR_SOLD status change inside the disputed period, or any bankruptcy or settlement note → EVIDENCE_CONFLICT (policy-heavy; supervisor decides). Other mismatches → MODIFY with the SoR values. All MATCH and every claim CONTRADICTED or NOT_ADDRESSABLE → VERIFY, subject to the existing claim rules.
4. Case view shows a status timeline (reported vs SoR) next to the month table; export adds a "Status and dates" section.
**Acceptance criteria.**
- AC-60.1 Property tests: no VERIFY with any status/date MISMATCH or NO_DATA; no MODIFY of DOFD ever.
- AC-60.2 On the generated status stratum, outcome agreement with the oracle is reported, and B2 (false verify) on that stratum is reported separately on the scorecard.
- AC-60.3 A settled-in-period fixture escalates EVIDENCE_CONFLICT with the rule ID shown (R-29).
- AC-60.4 A MODIFY of status produces per-CRA corrections whose next-cycle check covers the status field (R-57).
- AC-60.5 The ACCOUNT_STATUS checklist entries (STATUS_HISTORY, REPORTED_STATUS, DATES_CHECK plus the shared steps) are required before approval.

### R-61 Balance investigation
**Requirement.**
1. Compare the reported current balance and amount past due at the reported date with the SoR cycle values for that date (tolerance config, default 0 cents).
2. Reconcile the SoR cycle value with ledger postings in the window (last agreed balance to the reported date). If the ledger does not sum to the cycle value → EVIDENCE_CONFLICT (our own records disagree; never pick one).
3. Payment and payoff claims ("I paid it off on <date>", "payment of <amount>") map to ledger postings; a claimed payment with no matching posting → CLAIM_UNRESOLVED.
4. Outcome: mismatch with a reconciled SoR → MODIFY with SoR values; all match, ledger reconciles and claims resolved → VERIFY; else escalate.
5. Case view: a reconciliation table (reported, SoR, ledger sum, difference) with each posting cited.
**Acceptance criteria.**
- AC-61.1 Property tests: no VERIFY when reported ≠ SoR or the ledger does not reconcile.
- AC-61.2 A fixture with a payment posted before the cycle date but missing from the reported balance → MODIFY with the SoR value and the posting cited.
- AC-61.3 A fixture whose ledger sum differs from the SoR cycle balance → EVIDENCE_CONFLICT, never MODIFY.
- AC-61.4 A claimed payment with no posting → CLAIM_UNRESOLVED.
- AC-61.5 BALANCE checklist steps (LEDGER_WINDOW, BALANCE_RECON plus shared) are required before approval.

### R-62 Identity-theft block registry
**Problem.** SH 37 found furnishers with no procedures for ID-theft block notices, so blocked data was refurnished [F, A, S3]; 623(a)(6) and 605B set the duties (timing and scope: counsel).
**Requirement.**
1. A per-tenant **block registry**: {block_id, account, CRA(s), what is blocked (whole tradeline or listed fields), source ∈ {CRA_605B_NOTICE, CONSUMER_ID_THEFT_REPORT, CLIENT_DECISION}, received date, recorded by, status ACTIVE or RELEASED}. Only a SUPERVISOR records a block, normally from an ID_FRAUD_SUSPECTED case on client confirmation through the R-42 handoff; ADMIN cannot.
2. Effects: (a) R-57 raises a **blocked-data alert** when blocked information appears for that CRA in a next-cycle file, sorted first after ID fraud; (b) any new case on a blocked account shows the block at the top of the case view and the queue, and its BLOCK_REGISTRY step reads FOUND; (c) a blocked account can never get a VERIFY proposal (escalate with a new reason BLOCKED_ACCOUNT, added to the closed list).
3. Release needs a SUPERVISOR, a reason ≥10 characters and a client-confirmation reference; it is audited and never automatic.
4. ID-fraud cases record the IDENTITY_FRAUD required steps (§3) before the handoff, so the file shows the fraud checks *Suluki* credited.
5. Client portal: a list of active blocks for the tenant (masked account, CRA, since).
**Acceptance criteria.**
- AC-62.1 A next-cycle file that refurnishes a blocked tradeline yields a blocked-data alert; an unblocked account in the same file yields none.
- AC-62.2 A new dispute on a blocked account escalates BLOCKED_ACCOUNT; property test: no VERIFY on a blocked account.
- AC-62.3 ADMIN, SPECIALIST, AUDITOR and CLIENT_VIEWER cannot record or release a block (403, audited).
- AC-62.4 Release without a reason or client reference is refused; release is audited with old and new state.
- AC-62.5 The handoff of an ID-fraud case is blocked until the IDENTITY_FRAUD required steps are recorded (system or manual).
- AC-62.6 Counsel flag shown wherever the registry's timing rules are named; no statutory deadline computed from memory (ADR-010).

**UX and rulings (PM, 2026-12-06).** Design notes `docs/ux/batch2-design-notes.md`; UX-MC.1-4, UX-62.1-6, UX-60.1-5 and UX-61.1-6 are part of these specs. Proportional graphics are server-rendered SVG with geometry attributes (CSP). Rulings: (1) R-62: a SUPERVISOR may record a block from the registry page without a case, only with source CRA_605B_NOTICE or CONSUMER_ID_THEFT_REPORT, a reference and a received date; audited like case-based blocks. (2) R-62: the client portal shows active blocks plus a "Released" tab for releases in the last 90 days (config). (3) R-60: every cycle in the disputed period is compared; the field table headlines the latest cycle and lists only cycles with MISMATCH or NO_DATA, and the timeline shows all. (4) R-61: "last agreed balance" = the SoR cycle balance at the last cycle before the earliest disputed month; if none exists in the SoR window, the case escalates EVIDENCE_MISSING.

**Rulings on PR #51 (PM, 2026-12-08):** (1) A balance-only ACDV with no month uses the latest reported cycle on or before the ACDV received date; the BALANCE_RECON step says so. (2) The "Matches, escalated" chip is approved (fields match, case escalated for another reason). (3) Reconcile one running chain from the last agreed balance through **every** disputed cycle; any cycle where the ledger running sum differs from the SoR cycle balance → EVIDENCE_CONFLICT. (4) Confirmed: policy-heavy status changes (R-60.POLICY_STATUS) always escalate and are never corrected by the system. (5) Dates inside status claims ("opened March 2019") do not widen the payment-history month window; they map to DATES_CHECK only. (6) The 7-day posting lag for claimed payments is a config placeholder (`verified=false`), shown in the case view where it is applied; tracked as U60.

**Eval-guard rulings (PM, 2026-12-08; developer write-up `docs/engineering/proposed-guards-b2-b4.md`):** (1) **Revised after UX review of #42:** R-50 keeps its 50-character minimum. R-03's "fewer than 200 characters per page = unreadable" test applies only to PDF pages, where it detects image-only or scanned pages with a thin text layer. A `.txt` attachment or typed letter with any non-empty text is readable and fully processed. Reason: for plain text the rule marked short but fully read letters unreadable, which is over-escalation in production too, and no content is skipped. Empty text stays DOC_UNREADABLE. (2) G-a3: an IDENTITY_FRAUD class from the model routes ID_FRAUD_SUSPECTED even when the code maps to payment history. This is R-06's existing asymmetric fraud rule, so CLASS_CONFLICT there was a deviation; record CLASS_CONFLICT as a secondary reason. (3) G-b1: a month named only in the letter widens the comparison window (R-08 already defines disputed months as ACDV ∪ claim months); a widened month with no SoR data falls to NO_DATA → EVIDENCE_MISSING as today. G-a1, G-a2 and G-c approved. Every guard is measured on newly generated T1/T2 cases, never tuned on the frozen sets. Order: R-62 with G-a1/G-a2, R-60 with G-a3/G-b1, G-b2 and G-c, then R-61.

**Build order:** R-62 first (smallest, reuses R-42 and R-57), then R-60, then R-61; the shared routing and t1_frozen_v2 land with R-60.

## 4c. Batch 3 specs: direct disputes (Reg V 1022.43)
**Status:** written 2026-12-08, ready for UX and build after batch 2. Synthetic only. Duties come from 12 CFR 1022.43 and 15 USC 1681s-2(a)(3) (A-grade, primer log 2026-12-06); timing values are data in the deadline table with `source` and `verified=false` until counsel signs off (ADR-010: nothing computed from memory). No determination that a dispute is frivolous, irrelevant or excepted is ever made without a human. Not legal advice; every notice template is counsel-flagged.

### R-63 Direct-dispute intake
1. New channel `DIRECT` through the existing `AcdvSource`-style adapter (ADR-004): fixture letters arriving by mail scan, upload or email, mapped to the canonical `Dispute` with `channel=DIRECT`, received date, and the consumer's contact block. No ACDV fields are required.
2. Clock: due date = received date + the 611(a)(1) period from the deadline table (placeholder 30 days, `verified=false`), plus the conditional extension only when a human records that the consumer supplied additional relevant information. Internal target and AT_RISK/BREACHED behave as R-05.
3. Same pipeline after intake (classify, route, investigate per category, R-54 log, R-56 corrections), with category checklists unchanged.
4. Generator: direct-dispute letters with labels, including insufficient, duplicate-of-ACDV, credit-repair-prepared and identity-theft variants.
**AC-63.1** A DIRECT fixture creates a case with `channel=DIRECT`, the correct due date from the table, and the table version in the audit event. **AC-63.2** An ACDV and a DIRECT dispute on the same account and category within 90 days are linked as cross-channel repeats (R-66). **AC-63.3** Channel shown on queue, case view, portal and export.

### R-64 Sufficiency check and frivolous/irrelevant determination
1. Deterministic sufficiency check against 1022.43(d) only: account identifier; name and address or phone; the specific information disputed and the basis; supporting documents reasonably required. The system never asks for more than (d) (SH 32 found furnishers demanding more).
2. Proposed determinations: SUFFICIENT → investigate; INSUFFICIENT (lists missing (d) elements); SUBSTANTIALLY_SAME (matches a prior direct or ACDV dispute with no new information, R-66); EXCEPTION (a 1022.43(b) exception, e.g. prepared by a credit repair organization, with the exception named). Every non-SUFFICIENT outcome is a **proposal**; only a SUPERVISOR confirms it, with a reason.
3. On a confirmed INSUFFICIENT or SUBSTANTIALLY_SAME determination: generate a notice to the consumer (stub, NOT SENT) stating the reasons and the information needed to investigate, with a **5-business-day clock from the determination** (deadline table, `verified=false`). EXCEPTION outcomes record the exception; whether a notice is sent is a counsel item, so the default is a notice draft the supervisor may withdraw with a reason.
4. Identity-theft signals route as R-07 (handoff, R-62), never frivolous.
**AC-64.1** Property test: no case reaches a frivolous notice without a SUPERVISOR confirmation event. **AC-64.2** A letter missing the basis produces INSUFFICIENT naming exactly that element; the notice lists it. **AC-64.3** The notice clock starts at the confirmation time and breaches correctly across a weekend and a table holiday. **AC-64.4** The sufficiency check never lists an element outside (d) (test enumerates its outputs). **AC-64.5** A fraud-signal letter is never proposed frivolous.

### R-65 Results letter and CRA notification
1. After investigation, a **results letter** to the consumer (stub, NOT SENT) generated from templates plus the cited narrative (R-12 rules apply), before the due date, with outcome and any corrections.
2. If the investigation finds the information inaccurate, R-56 corrections go to **every** CRA in the furnishing record (all as AUD_STUB, since there is no ACDV), plus the SoR instruction.
3. Proof-of-sending field on the letter record is a placeholder (NOT SENT) so the export shows where real proof would sit.
**AC-65.1** Every approved DIRECT case has exactly one results letter version per approval, dated before the due date or flagged BREACHED. **AC-65.2** A MODIFY on a DIRECT case yields AUD_STUB corrections for every furnished CRA and none of channel ACDV_RESPONSE. **AC-65.3** R-51 scan passes on both letter templates.

### R-66 Dispute flag and cross-channel duplicates
1. While a DIRECT dispute is open, the furnishing instruction for every furnished CRA must carry the dispute flag (compliance-condition code placeholder table, `verified=false`); at close the flag is removed or changed per the table (CFPB 2021: remove or change after investigation).
2. R-57's next-cycle check gains two alerts: **flag missing** on an open DIRECT dispute, and **flag left on** after close.
3. Cross-channel duplicate match: account + category within 90 days (config) across DIRECT and ACDV links the cases and feeds R-64's SUBSTANTIALLY_SAME proposal; the reviewer sees both cases side by side.
**AC-66.1** A next-cycle file missing the flag for an open DIRECT dispute raises exactly one alert per CRA. **AC-66.2** A flag still present after close raises an alert; a removed flag raises none. **AC-66.3** Linked cross-channel cases show each other in the case view and export.

**UX and rulings (PM, 2026-12-08).** Design notes `docs/ux/batch3-direct-disputes-design-notes.md`; UX-63.1-3, UX-64.1-5, UX-65.1-3, UX-66.1-3b are part of these specs. (1) The consumer contact block shows in the case header for SPECIALIST/SUPERVISOR: name, city and state, phone and street masked by default with the audited "Show" reveal of UXF-4; CLIENT_VIEWER sees initials only. (2) A consumer follow-up on the same account and category that arrives **before the case closes** attaches to the open case as new correspondence (audited); if it supplies additional relevant information, the reviewer may record the R-63 conditional extension. A follow-up **after close** opens a new case linked to the closed one and is evaluated for SUBSTANTIALLY_SAME.

**Rulings on PR #56 (PM, 2026-12-11):** (1) Keep the received date as day 1 (2 Dec → due 31 Dec): it errs one day early, consistent with R-05; counsel confirms the counting convention (logged). (2) Until R-65 ships, "closed" = APPROVED, SUBMITTED_STUB or OUT_OF_SCOPE. (3) A follow-up with no quoted reference that matches an open DIRECT case on account + category is **proposed** as an attachment; it stays its own linked case until a SPECIALIST or SUPERVISOR confirms the attach (audited), so a new dispute is never swallowed silently. (4) AUDITOR sees the contact block masked and may use the audited Show; ADMIN sees it masked with no Show (ADMIN takes no case actions). (5) A cross-channel pair that is also a repeat shows both: "Repeat" and the cross-channel link mean different things. (6) Yes, block approval of DIRECT cases until R-65 ships, with the message "Results letter not built yet".

**Further rulings (PM, 2026-12-11):** (7) A NOT_FOUND result on any required step that is not marked `nothing_found_is_normal` (evidence-critical: SOR_ACCOUNT, LEDGER_WINDOW, PAYMENT_PROFILE, FURNISHING_RECORD, STATUS_HISTORY, REPORTED_STATUS, BALANCE_RECON, IDENTITY_MATCH) blocks a VERIFIED proposal and escalates EVIDENCE_MISSING. Rules version bump, property test, and paired eval re-run. (8) A confirmed follow-up attach closes the follow-up case in a new terminal state ATTACHED, linked to the joined case; the portal counts the pair once and the follow-up has no SLA of its own.

**Build order:** R-63, then R-66's duplicate match (needed by R-64), then R-64, then R-65, then the R-66 flag alerts.

## 4d. Batch 4 specs: coverage II (ownership, mass and template disputes)
**Status:** written 2026-12-08, ready for UX and build after batch 3. Synthetic only. The system never proposes DELETE (R-10 unchanged); an ownership dispute that should end in deletion is a supervisor decision with second approval (R-19). Identity-theft signals still route first (R-07, R-62).

### R-67 Non-fraud ownership ("not mine", mixed file, authorized user)
**Problem.** "Not mine" is the largest dispute group (33%, CFPB 2011 [A, dated]). Not all of it is identity theft: mixed files (a CRA attached someone else's tradeline), authorized-user and joint-account disputes. Verifying someone else's account onto a consumer's file is high harm.
**Requirement.**
1. SoR gains per account: holders and roles (placeholder ECOA-style table, `verified=false`: INDIVIDUAL, JOINT, AUTHORIZED_USER, CO_SIGNER), and per holder: name, address history, SSN last 4, date of birth (all synthetic). ACDV fixtures carry the CRA's consumer identifiers.
2. Identity match per strong identifier (SSN last 4, DOB) and supporting identifier (name, any address in history): MATCH, MISMATCH, NO_DATA. Investigation steps: IDENTITY_MATCH, HOLDER_ROLE, ACCOUNT_OPENING (R-62 data).
3. Outcome rules: any fraud signal → R-07 rule 1. Any strong-identifier MISMATCH or NO_DATA → ESCALATED / OWNERSHIP_MISMATCH (new closed-list reason), with a supervisor note that deletion needs second approval. Consumer is AUTHORIZED_USER or CO_SIGNER → ESCALATED / OWNERSHIP_POLICY (client policy decides; candidate for R-42 handoff). VERIFY may be proposed only when both strong identifiers MATCH, the consumer is an INDIVIDUAL or JOINT holder, an account-opening record exists, and no claim is SUPPORTED.
4. Case view: an identity-match table (ACDV vs SoR per identifier, masked per UXF-4) and the holder role.
**AC-67.1** Property test: no VERIFY unless both strong identifiers MATCH and the opening record exists. **AC-67.2** An authorized-user fixture escalates OWNERSHIP_POLICY. **AC-67.3** A mixed-file fixture (SSN last 4 differs) escalates OWNERSHIP_MISMATCH and never drafts a VERIFY narrative. **AC-67.4** Identifiers are masked by default; reveal is audited. **AC-67.5** t1_frozen_v3 adds ≥150 ownership should-not-verify cases; B2 reported for that stratum.

### R-68 Mass, template and credit-repair dispute detection
**Problem.** Complaints average 6.6 disputed items and the CFPB flags "credit washing" (611(e) report, Dec 2026 [A]); credit-repair-prepared direct disputes fall under a 1022.43(b) exception.
**Requirement.**
1. Near-duplicate detection across a tenant's disputes in a rolling 30 days (config): normalised text shingles, similarity ≥ threshold (config, placeholder 0.85) → TEMPLATE_CLUSTER tag with the cluster ID and size.
2. Credit-repair markers (placeholder pattern table, `verified=false`): organisation letterhead or signature, "credit repair", identical item lists. Tag CRO_SUSPECTED.
3. Effects: **ACDV cases are always investigated** (a tag never denies or shortens an investigation). For DIRECT cases, CRO_SUSPECTED feeds R-64's EXCEPTION proposal (supervisor confirms). Multi-item letters split into one claim per item (R-11), so no item is silently dropped.
4. Supervisor view: clusters with size, first and last seen, channels and outcomes; portal shows the count per period (analytics for the client, no consumer text).
**AC-68.1** Generated clusters of k templated letters with light edits are grouped with recall ≥ 95% and no cross-tenant grouping (test). **AC-68.2** An ACDV with TEMPLATE_CLUSTER follows the normal pipeline (property test: tags never change outcome rules). **AC-68.3** A DIRECT letter with CRO markers yields an EXCEPTION *proposal* only. **AC-68.4** A 7-item letter produces 7 claims, each mapped or escalated.

**UX and ruling (PM, 2026-12-08).** Design notes `docs/ux/batch4-ownership-and-clusters-design-notes.md`; UX-67.1-4 and UX-68.1-6 are part of these specs. Ruling: a reviewer may EDIT an ownership case to VERIFY while a strong identifier is MISMATCH or NO_DATA only with a reason code and text (≥10 characters), a visible warning line, and a **second approval by a different SUPERVISOR** (R-19 extended to this case). AC-67.6: a test that such an edit cannot reach the package without the second approval.

**Build order:** R-68 detection first (small, no rules change), then R-67.

## 5. Founder track (Sriram; not code)
1. **Batch order** (decision card 2026-12-06).
2. **Vendor-risk pack** as a sales artifact: subprocessors (LLM provider and its retention terms), data-flow diagram, US data location, SOC 2 plan, AI governance summary from R-59, examiner access, BCP. PM can draft it once you say who it is for.
3. **SOC 2 readiness** timing (U46, memo D9): Type II needs about 12 months of observation, so it gates a 2027 pilot.
4. **ZDR confirmation** (ADR-006): until then R-59's model-dependent numbers are stand-in only, which weakens the "measured quality" position (U51).
5. **Counsel** items from BBN plus U42 (who is named as submitter now that e-OSCAR shows "Submitted By").

## 6. Open questions and new unknowns
U56-U59 added to `docs/UNKNOWNS.md` from BBN: current dispute-code distribution (U56), direct vs ACDV volume (U57), Bridgeforce pilot results (U58), whether OCC 2026-13 / SR 26-2 treats LLM drafting tools as models (U59).

## 7. Self-review
- Every bank need traces to a graded source in BBN or the PRD; opinions labelled. Yes.
- Each batch-1 requirement has testable acceptance criteria and states what it does not claim. Yes.
- No safety requirement weakened; no R-ID renumbered; new IDs R-54 to R-70. Yes.
- Regulatory duties used in specs (623(b)(1)(D)-(E), 623(a)(3), 623(a)(6), 1022.43) are A-grade in BBN or the primer log; code values (AUD layout, compliance condition codes) stay placeholders, `verified=false`. Yes.
- Decisions that are Sriram's (batch order, client-facing scorecard, vendor pack audience, SOC 2) are flagged, not made. Yes.
