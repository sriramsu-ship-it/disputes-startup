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

## 4. Batch 1 specs (recommended order)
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
