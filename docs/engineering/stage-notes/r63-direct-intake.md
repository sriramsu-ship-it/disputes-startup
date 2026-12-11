# R-63 Direct-dispute intake, with R-66 item 3 cross-channel duplicate match

Spec: `docs/product/roadmap-2026-12.md` §4c R-63 (AC-63.1 to 63.3), R-66 item 3, and the PM rulings (1) and (2) of 2026-12-08. Design: `docs/ux/batch3-direct-disputes-design-notes.md` §1, §2 and §6 (UX-63.1 to 63.3, UX-66.3a/b, UX-66.4/5). Synthetic only. Not legal advice. Every timing value is placeholder data with `verified=false` and is flagged for counsel (ADR-010).

## Built
- **Contract (ADR-004):** `disputes_core.contracts` has `CHANNEL_DIRECT`, the `DirectDisputeSource` protocol, `FixtureDirectSource`, `direct_to_dispute`, and `envelope_to_dispute`, which picks the mapper by schema version. A direct letter uses our own placeholder envelope, `placeholder-direct-0.1.0`, which needs no ACDV fields. The mailroom letter reference is carried as `control_number`, so a re-delivered letter is an R-04 duplicate, and it is shown as "Our reference". The `Dispute` dataclass gains three fields: `intake_route` (MAIL_SCAN, UPLOAD or EMAIL), `consumer_contact` and `follow_up_to`.
- **Validation:** a DIRECT dispute is INTAKE_INVALID only when its received date is missing or not ISO. An incomplete letter is the R-64 sufficiency check, never an intake rejection.
- **Due date (AC-63.1):** `intake/direct.py` computes the due date from `reference_tables/direct_dispute_deadlines.json` 0.1.0 (verified=false). The placeholder is 30 calendar days with the received date as day 1, so 2 Dec gives a due date of 31 Dec. The rule detail, including table id, version and verified flag, is recorded in `INTAKE_VALIDATED.due_date_rule` and in the INTAKE artifact. If the table is malformed, the case escalates INTAKE_INVALID and no due date is guessed. The internal target and the AT_RISK and BREACHED states come from R-05, unchanged.
- **Classification:** a DIRECT letter has no dispute codes, so the code-versus-letter disagreement check is skipped for it. An UNCERTAIN reading still escalates as CLASS_CONFLICT. ACDV behaviour is unchanged (`agents/classify.py`, guarded by channel).
- **Cross-channel match (R-66 item 3, AC-63.2):** `direct_cases.cross_channel_matches` is pure. It matches on the same account and a shared category, received within `cross_channel_window_days` (config, default 90), in either date order, inclusive. The pipeline step `_link_cross_channel` writes:
  - `case_links` (migration 0090, insert-only, kind CROSS_CHANNEL, rule id, version and basis)
  - `CROSS_CHANNEL_LINKED` on both case chains
  - a `PRIOR_DISPUTES` investigation step (FOUND or NOT_FOUND)

  The link only records the match; R-64 will read it for SUBSTANTIALLY_SAME. Nothing here proposes or decides anything.
- **Follow-up correspondence (ruling (2), amended by PM ruling 2026-12-11 (3)):** a DIRECT letter that quotes "Our reference" of an earlier DIRECT case on the same account always opens its own case. Then:
  - If the earlier case is open, the two are linked `PROPOSED_ATTACH` (`ATTACH_PROPOSED` on both chains). Nothing is attached until a SPECIALIST or SUPERVISOR presses "Confirm attach to …" on the follow-up case (`direct_cases.confirm_attach`). That copies the letter onto the earlier case in `case_correspondence` (with `source_case_id`, `attached_by`, `attached_role`), and records `CORRESPONDENCE_RECEIVED` on the earlier case and `ATTACH_CONFIRMED` on both. The follow-up case stays open and unchanged. Confirmation is refused if the earlier case has closed in the meantime.
  - If that case is closed (APPROVED, SUBMITTED_STUB or OUT_OF_SCOPE), the letter opens a new case linked FOLLOW_UP_AFTER_CLOSE.
  - If the quoted reference does not qualify (wrong account, unknown, or not DIRECT), the letter opens an ordinary case and the reason is recorded in `CASE_CREATED.follow_up`.

  When a reviewer opens a correspondence item, `CORRESPONDENCE_OPENED` is recorded once. Database triggers allow only that first opening to be written.
- **Extension (R-63 item 2), backend only:** `direct_cases.record_extension` takes a SPECIALIST or SUPERVISOR, a reason of at least 10 characters, and correspondence received on or before the due date. It can be recorded at most once per case (`due_date_extensions`). It records `DUE_DATE_EXTENDED` with the old and new due dates and the table version. It is tested, but **there is no UI control yet**.
- **Screens:**
  - **Queue:** an outlined channel tag after the case ID, and a "Direct disputes N" tab.
  - **Case header for Direct cases:** "Direct · received by mail scan 11 Dec · Our reference …". The ruler's due line reads "(placeholder 30 days, received date counted as day 1, not verified)".
  - **Contact block (ruling (1)):** name, city and state are shown. Street and phone are masked, and only a SPECIALIST or SUPERVISOR gets the "Show" reveal, audited as `CASE_FIELD_REVEALED` with field `consumer_contact` and re-masked on the next load. AUDITOR and ADMIN see the masked block without Show.
  - **Link banner:** shown on both cases, with a Compare link.
  - **Compare view** (`/ops/t/<t>/cases/<id>/compare/<other>`, linked cases only, 404 otherwise): rows for Disputed, Consumer's claim, Documents, Outcome and a generated "New information?" row. That row lists documents (by hash) and claims (by text) that are absent from the other case, or reads "None found".
  - **Correspondence panel:** a "New" tag until a reviewer opens the item.
- **Portal:** a Channel column and a "Direct only" filter chip. A Direct case header shows the consumer's initials only.
- **Export:** `channel_words`, for example "Direct dispute (Reg V 1022.43), received by mail scan on 11 Dec 2026; due … (placeholder 30 days …, not verified, table direct_dispute_deadlines 0.1.0)". It also carries `linked_cases` in both directions and `correspondence`. The **client copy** reduces the contact block to initials and withholds street, zip and phone wherever they appear, letter text included.
- **Generator:** `synthgen/direct.py` covers these variants: standard, insufficient (missing basis), duplicate_of_acdv, credit_repair, identity_theft, follow_up_open and malformed_date. Each comes with oracle labels: sufficiency, missing elements, exception, expected link and expected route. Generation is deterministic.
- **Demo:** the committed fixture `src/data/fixtures/direct_v1` holds D1 (Direct, mail scan) and the D2 pair (ACDV received 12 days earlier, then Direct). `disputes/demo/direct.py` seeds it through the real pipeline and is hooked into `seed-guided`. Platform code does not import synthgen.

## PM ruling 2026-12-11 (questions from HANDOFFS 2026-12-11) and UX review fixes
PM rulings:
1. The received date stays day 1. No change. The counsel flag stays.
2. Closed means APPROVED, SUBMITTED_STUB or OUT_OF_SCOPE until R-65. No change.
3. **Propose, don't auto-attach.** See "Follow-up correspondence" above. Migration 0090 (not yet merged, edited in place) adds the link kind `PROPOSED_ATTACH` and the columns `source_case_id`, `attached_by` and `attached_role` on `case_correspondence`. These are immutable under the existing trigger, and a unique index allows each follow-up case to be attached once. `confirm_attach` is denied to AUDITOR and ADMIN (403 from the web, audited as an access denial).
4. **AUDITOR** gets the masked contact block with the audited "Show contact details". **ADMIN** gets the masked block without Show (403 on POST).
5. A cross-channel pair that is also an R-04 repeat shows both flags.
6. **Approving a DIRECT case is blocked** through `casedata.approval_blockers` with "Results letter not built yet. …". This uses the same mechanism as the other blockers, so the Decision panel shows it and `approve` raises.

UX review fixes (`/mnt/project-files/ux/pr56-direct-intake-review.md`):
- **M1, inline reveal links.** The links now read "Show account number" and "Show contact details" and sit inline after the masked values. Root cause of the stray lines: each reveal `<form>` sat inside a `<p class="case-meta">`. The HTML parser closes a `<p>` when it meets a `<form>`, so the button fell out onto its own block. The header lines are now `<div>`s. A test checks that no `<p>` wraps the header forms.
- **M2, contact block.** The contact block is two lines: name and place, then street and phone with the Show link. The header column gets `min-width: 0` and the block gets `max-width: 34rem`. In the screenshot it no longer touches "Internal target".
- **M3, queue chips.** The ACDV row shows "Linked · also by direct letter" and the Direct row shows "Linked · also by ACDV" (`direct_view.linked_chips`, CROSS_CHANNEL links only). "Repeat" stays only where R-04 applies (ruling 5).
- **M4, furnishing step (root cause).** It was a data bug, and there was a second, logic bug behind it:
  - **Data:** `data/fixtures/direct_v1` had no `sor_furnishing.jsonl`, because `synthgen.direct.build_demo_fixture` never built one. `MockSystemOfRecord.get_furnishing` therefore returned None for both demo accounts, and step #12 recorded NOT_FOUND "no furnishing record". The generator now builds the records with `synthgen.furnishing.build`, so the ACDV's CRA is always furnished (AC-55.2). The fixture is regenerated: the envelopes and accounts are byte-identical and `sor_furnishing.jsonl` is new.
  - **Logic:** with a record present, a DIRECT case would have read MISMATCH ("requesting bureau None is not among them"), because a direct dispute has no requesting bureau. The pipeline now records FOUND with "direct dispute, no requesting bureau".
  - **Whether a NOT_FOUND required step should block VERIFIED:** R-54 does not say so. R-54 item 3 and the rulings count NOT_FOUND as recorded, and only UNAVAILABLE fails to count. No requirement makes a FURNISHING_RECORD NOT_FOUND block VERIFY, so I did not change the decision rules. The UX point is logically fair and goes to the PM as a question (HANDOFFS).
  - Regression tests: `test_d2_pair_reads_the_furnishing_record`, and a fixture check that every demo account has a furnishing record containing the ACDV's CRA.
- **M5, portal.** Screenshots of the portal list with the Channel column and the "Direct only" filter. The list shows no consumer names. The case page shows initials only (existing test).
- **Should-fixes done:**
  - 6: one header order for Direct cases.
  - 7: the link banner uses the info style with a teal left rule.
  - 8: the compare page has 14px sans column headers. "New information?" spans both columns and names what was checked, and a row with new information is tinted. A "Same documents?" row compares by SHA-256. The outcome reads "Open · proposed: …", and the intro text is the reviewer's.
- **Should-fix skipped:** 9, shortening the due-date wording to "30 days from receipt". It would conflict with ruling 1's day-1 wording, so it needs PM or UX copy (HANDOFFS).

Screenshots: `/mnt/project-files/dev/r63/fixes/` (1366x768 viewport).

## PM ruling 2026-12-11 (attach closes the follow-up) and UX re-check follow-ups F1-F6
- **ATTACHED (PM ruling 2026-12-11):** a confirmed attach closes the follow-up case in the new terminal state
  `ATTACHED`, linked to the case it joined. Migration `0091_attached_state.sql` adds `cases.attached_to_case_id`
  with a CHECK that it is set exactly when the state is ATTACHED (and never to itself). `state_machine`: ATTACHED is
  reachable from DRAFT_READY, ESCALATED, IN_REVIEW and AWAITING_SECOND_APPROVAL, only by a person, only with the joined
  case, and nothing leaves it, so a reopened joined case never reopens the attached one. `direct_cases.confirm_attach`
  does the correspondence copy, ATTACH_CONFIRMED on both chains and the STATE_CHANGED (reason `R-63.ATTACHED`,
  `attached_to_case_id` in the payload) in one transaction. ATTACHED is in the closed-state lists of direct_cases,
  handoff and clock_refresh (no SLA refresh or breach). **Portal:** the pair counts as one dispute: the dashboard and
  the case list exclude ATTACHED (counts still reconcile); the attached case's own page says it joined the other and
  shows no deadline ruler. Ops: the attached case shows "Closed as attached to ..." and no deadline ruler.
- **UX F1-F6** (`/mnt/project-files/ux/pr56-direct-intake-review.md`, re-check list): F1 due-date copy "Due 9 Jan 2027
  (placeholder: 30 days counting the received date as day 1, not verified)"; F2 portal "Due date" and "Our target"
  headers (case list and needs-action table); F3 "Blocked until the results letter is built." (no "Blocked:" prefix when
  it is the only blocker); F4 "Attach to <case>" secondary button, banner says what happens to both cases; F5 queue
  chips and the reason filter use plain labels ("Document can't be read", "Disputed months unclear", others from
  REASON_LABELS), raw code kept as the chip title; F6 rows that span both compare columns get a tinted full-width cell.
- Tests: `test_r63_direct.py` (attach closes as ATTACHED; terminal and survives the joined case moving; DB CHECK;
  portal counts once and no SLA), `test_r63_web.py` (banner, button, closed note, no ruler, F2/F3/F5/F4/F6). Screens:
  `/mnt/project-files/dev/r63/followup/` (a1-a3 ATTACHED, f0 R-54, f1-f6 UX).

## Tests run (2026-12-11, from `src/`)
- After the rulings and fixes: `test_r63_direct.py` and `test_r63_web.py` have **26 tests, all passed** (250 passed across all the listed files). These also passed: `test_demo_guided`, `test_hardening_portal`, `test_hardening_attacker`, `test_web_actions`, `test_web_http`, `test_package_export`, `test_platform_foundation`, `test_batch2_wiring`, `test_investigation_log`, `test_investigation_ui`, `test_uxf`, `test_agents_pipeline_e2e`, `test_schema`, `test_block_registry`, `test_demo_health`, `test_pipeline_guards`, `test_contracts` and `test_platform_core_pipeline`. The full suite was not run.

Earlier run, before the rulings:
- New: `tests/test_r63_direct.py` (14) and `tests/test_r63_web.py` (9). **23 passed.**
- Existing suites that could be affected: `test_agents_classify`, `test_agents_pipeline_e2e`, `test_batch2_wiring`, `test_block_registry`, `test_contracts`, `test_demo_guided`, `test_demo_health`, `test_hardening_attacker`, `test_hardening_portal`, all `test_intake_*`, `test_package_export`, `test_pipeline_guards`, `test_platform_core_pipeline`, `test_platform_foundation`, `test_schema`, `test_web_actions` and `test_web_http`. **All passed.** The full suite was not run.

## Not done, gaps, risks
- **Approving a DIRECT case is blocked** until R-65 (PM ruling 2026-12-11 (6)). The results letter and the per-CRA corrections are R-65.
- **The extension UI is not built** (UX-66.6). Arriving correspondence does not yet re-run a sufficiency check, because R-64 is not built.
- **The extension check does not model 1681i(a)(1)(C).** Under (C), the extension does not apply once the information is found inaccurate or incomplete or cannot be verified. This is a counsel item.
- **A cross-channel pair is also an R-04 repeat** when the ACDV came first. Both flags are shown, per ruling 5.
- **Follow-up matching is on the quoted reference and the account only, not the category.** The category is unknown until the letter is classified, which happens after attachment. This is a PM question.
- **The intake-invalid label reads "Bureau request is incomplete"** for a Direct case with a bad received date. The wording should change.
- **Contact block in a staff export:** the staff export shows the contact block unmasked, as it does the account number. This is consistent with ADR-009 §4, but the PM should confirm it.
- **Letter text and PII:** extracted letter text on the staff case page is not masked for street or phone. This is the existing behaviour for letters.

## Threat notes (new surface)
- **Quoted reference:** a consumer letter can quote any reference. It attaches only to a DIRECT case in the same tenant on the same account, and every outcome, including no match and its reason, is audited.
- **Correspondence text:** this is untrusted consumer text. It is rendered autoescaped and never reaches the model in R-63.
- **Contact reveal:** limited to SPECIALIST, SUPERVISOR and AUDITOR, audited, and re-masked on the next load.
- **Proposed attach:** a quoted reference can only *propose*. A person confirms it, with role checks, and it is audited on both chains. A forged reference can no longer fold a new dispute into another case. The compare view is limited to linked pairs in the caller's tenant.
- **Client portal:** the client sees the consumer's initials only. The client export withholds street, zip and phone.

## UX review of PR #59 (2026-12-11): must-fixes 1-3, small items 4-5
1. **Attached case out of open views.** The open queue, Direct tab count, state and flag filters already used
   OPEN_STATES (no ATTACHED); the f5 screen was taken before the attach (00004 still ESCALATED then). Added: in
   "Everything" an ATTACHED row shows no clock, target, due date, reasons or proposal, only "Attached to <case>", and
   it never counts toward the queue's priority/BREACHED alert position.
2. **Attached case asks for no work.** No approval callout, no required-step tallies (panel or Decision), no
   blockers; steps collapse under "Steps recorded before it was attached (N)". One banner: "Closed as attached to <case>
   by Sam Okafor, 11 Dec. The dispute is handled there." (the separate green notice is gone). Banners and "opened by"
   use the user's display name (`direct_view.person`, " (SYNTHETIC)" suffix dropped), not the user ID.
3. **Where the flags went.** 00002's "Document can't be read" / "Disputed months unclear" came from the screenshot run
   reusing `test_ux_followups_f2_f3_f5`, which sets those reasons on D2 by hand to test the chip words; a clean run
   leaves 00002 with no reasons. 00001 did already list the attached letter ("Letter and 1 document, 9 Dec by upload",
   New); now it also says "(attached from <case>)" with a link, and the queue shows "New correspondence to review" on
   00001 until a reviewer opens it. 00001's own escalation reasons are not changed by an attach (no new decision).
4. Portal: an attached letter shows "Outcome: see <joined case>".
5. Nothing-found wording: "Triggered by: no record found for a required check (bureaus this account is reported to).
   Someone must find it before the case can be verified."
Test: `test_r63_web.py::test_ux_pr59_attached_case_leaves_open_views_and_asks_for_no_work`. Screens
`/mnt/project-files/dev/r63/followup2/`.
