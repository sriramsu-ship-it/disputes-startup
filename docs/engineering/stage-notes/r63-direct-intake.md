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
- **Follow-up correspondence (ruling (2)):** a DIRECT letter that quotes "Our reference" of an earlier DIRECT case on the same account is handled by the earlier case's state:
  - If that case is open, the letter is attached to it in `case_correspondence` (`CORRESPONDENCE_RECEIVED`) and no new case is created. The pipeline result is `CORRESPONDENCE_ATTACHED`.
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

## Tests run (2026-12-11, from `src/`)
- New: `tests/test_r63_direct.py` (14) and `tests/test_r63_web.py` (9). **23 passed.**
- Existing suites that could be affected: `test_agents_classify`, `test_agents_pipeline_e2e`, `test_batch2_wiring`, `test_block_registry`, `test_contracts`, `test_demo_guided`, `test_demo_health`, `test_hardening_attacker`, `test_hardening_portal`, all `test_intake_*`, `test_package_export`, `test_pipeline_guards`, `test_platform_core_pipeline`, `test_platform_foundation`, `test_schema`, `test_web_actions` and `test_web_http`. **All passed.** The full suite was not run.

## Not done, gaps, risks
- **Approving a DIRECT case still builds the ACDV-shaped response package** (no CRA, no ACDV). The results letter and the per-CRA corrections are R-65. Until R-65, approving a DIRECT case in the demo produces a package that means nothing for a direct dispute. The case is not blocked.
- **The extension UI is not built** (UX-66.6). Arriving correspondence does not yet re-run a sufficiency check, because R-64 is not built.
- **The extension check does not model 1681i(a)(1)(C).** Under (C), the extension does not apply once the information is found inaccurate or incomplete or cannot be verified. This is a counsel item.
- **A cross-channel pair is also an R-04 repeat** when the ACDV came first. The queue shows "Repeat" as well as the link banner.
- **Follow-up matching is on the quoted reference and the account only, not the category.** The category is unknown until the letter is classified, which happens after attachment. This is a PM question.
- **The intake-invalid label reads "Bureau request is incomplete"** for a Direct case with a bad received date. The wording should change.
- **Contact block in a staff export:** the staff export shows the contact block unmasked, as it does the account number. This is consistent with ADR-009 §4, but the PM should confirm it.
- **Letter text and PII:** extracted letter text on the staff case page is not masked for street or phone. This is the existing behaviour for letters.

## Threat notes (new surface)
- **Quoted reference:** a consumer letter can quote any reference. It attaches only to a DIRECT case in the same tenant on the same account, and every outcome, including no match and its reason, is audited.
- **Correspondence text:** this is untrusted consumer text. It is rendered autoescaped and never reaches the model in R-63.
- **Contact reveal:** limited by role, audited, and re-masked on the next load. The compare view is limited to linked pairs in the caller's tenant.
- **Client portal:** the client sees the consumer's initials only. The client export withholds street, zip and phone.
