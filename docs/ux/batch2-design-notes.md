# Batch 2 design notes: R-62 block registry, R-60 account status, R-61 balance, multi-category cases

UX designer, 2026-12-06. Spec: `docs/product/roadmap-2026-12.md` §4b. Same constraints as batch 1: Jinja, strict CSP (no inline script and no `style=` attributes), plain words from the label table, colour always paired with text, R-51 claim-safe copy, synthetic only.

**Drawing under the CSP.** Proportional graphics (the status timeline, balance bars) are server-rendered inline `<svg>` that uses geometry attributes (`x`, `width`, `y`, `height`, `class`). Those are attributes, not styles, so the CSP allows them. Colours come from classes in app.css. Each graphic is `aria-hidden="true"`, and a table beside it carries every fact.

---

## 0. Several categories on one case (shared, build with R-60)

The page must not grow by a full panel per category. The pattern is a summary first, then the details.

### "What was compared" strip
At the top of the main column, under the investigation panel, one row per category, each with one line:

| Category | Summary (generated) | Result |
|---|---|---|
| Payment history | 1 month compared | Matches |
| Account status | 5 fields compared: status, 4 dates | **1 differs: date closed** |
| Balance | Reported $5,822 vs our record $5,589; ledger reconciles | **Differs by $233** |

- The result chip uses the batch 1 month chips: Matches (neutral), Differs (red), No record (amber). If any field in a category differs, the row shows "Differs" and names the fields.
- Each category name links to its section below.

### One `<details>` section per category
- **Opens by default** when the category has any Differs or No record result, and stays closed when everything matches. A three-category case with clean status and balance adds two one-line summaries, not two panels.
- Order: categories with problems first, then the rest in a fixed order (payment history, status, balance).
- The section's `<summary>` repeats the strip line, so a reader who jumps in still sees the verdict.

### Verdict across categories
The verdict line (or "Why the system proposed this" until the redesign ships) names the deciding category: "Escalated because account status: the first delinquency date differs, which the system never changes. Payment history and balance match." One MODIFY lists all corrected fields grouped by category.

### UI acceptance criteria
- **UX-MC.1** A case with N categories renders a "What was compared" strip with exactly N rows, each with a generated summary and a result chip in words.
- **UX-MC.2** Category sections are `<details>`, open by default only when the category has a Differs or No record result; problem categories come first.
- **UX-MC.3** At 1366×768, a three-category case whose categories all match adds no more than 200 px over a single-category case.
- **UX-MC.4** The verdict text names the deciding category and rule; a MODIFY lists corrected fields grouped by category.

---

## R-62 Identity-theft block registry (first priority)

### Block banner (case view and queue)
- **Case view:** a full-width banner at the very top of the main column, above the investigation panel, in the fraud purple tint (`--fraud`, `--fraud-bg`), `role="status"`:
  > **Blocked account.** Identity-theft block active since 12 Nov 2026 for SYNTH-CRA-1, SYNTH-CRA-3 · whole tradeline · source: bureau block notice. This case cannot be proposed as Verified. [View block]
  When only some fields are blocked: "Blocked fields: balance, payment history from Mar 2026".
- **Queue:** the purple left edge, plus a "Blocked account" chip in the Dispute column. It sorts as the spec says (escalated BLOCKED_ACCOUNT). The chip text is what carries the meaning; the colour repeats the ID-fraud colour on purpose.
- **Investigation panel:** the BLOCK_REGISTRY step reads "Block registry: active block found" (neutral chip "Found", with the block link as evidence).

### Recording a block (SUPERVISOR only)
Where: on an ID-fraud case, in the decision panel, once the R-42 handoff is closed with "Continue", or from the registry page ("Record a block"). The form is a `<details>`, "Record an identity-theft block":

| Field | Control | Copy and rules |
|---|---|---|
| Account | read-only on a case; select on the registry page | masked, with a Show link (UXF-4) |
| Bureaus | checkboxes, defaulting to every bureau in the furnishing record | "Which bureaus the block applies to" |
| What is blocked | radio: Whole tradeline · Listed fields only, then field checkboxes (status, balance, payment history months, dates) | Shown only when "Listed fields" is chosen (server re-renders on submit; no JS). |
| Source | select: Bureau block notice (605B) · Consumer identity theft report · Client decision | Plain words; the enum is kept in the audit record |
| Received | date input | "Date the notice or report was received" |
| Client confirmation | text, required | "Reference for the client's confirmation (ticket or email ID)" |
| Note | textarea, optional | |
| | button (secondary) "Record block" | |

- Under the form, a muted counsel line: "When and how long blocks apply is for counsel to confirm. This tool records blocks; it does not compute deadlines." Use this line wherever timing is named (AC-62.6).
- **Handoff gate (AC-62.5):** while the IDENTITY_FRAUD required steps are missing, the "Hand to the client" button is disabled and lists the missing steps, linking to the R-54 manual-step form, the same pattern as the approval blocker.

### Releasing a block
On the registry page and the block detail, a `<details>` "Release block" with: Reason (textarea, at least 10 characters), Client confirmation reference (required), and a red-outline secondary button "Release block". It never sits next to Record. On success the banner on related cases disappears, and the block's history shows "Released 3 Dec by S. One (supervisor): <reason>".

### Registry page `/ops/t/<tenant>/blocks` (SUPERVISOR, ADMIN read-only, AUDITOR read-only)
- Tabs: Active N · Released N.
- Table: Account (masked) · Bureaus · What is blocked · Source · Since · Recorded by · Related cases (count, linked) · Status.
- "Record a block" (SUPERVISOR only) above the table. **Without a case (PM, 2026-12-06):** the Source select offers only Bureau block notice (605B) and Consumer identity theft report (Client decision needs a case), and Reference and Received become required. The form says: "Recording without a case: a notice reference and received date are required."

### Blocked-data alert (queue)
The R-57 alert row pattern with a stronger label: purple edge, Dispute column "**Blocked data refurnished:** whole tradeline to SYNTH-CRA-1 in the 3 Dec file", sorted first after ID fraud. The case banner and actions are the same as R-57 (Acknowledge, Raise with client). The client item reads: "Blocked data refurnished: account ••••4332 appears in your 3 Dec file to SYNTH-CRA-1 despite an active identity-theft block. Remove it from your next furnishing file."

### Client portal: active blocks
A panel below Needs your action: "Identity-theft blocks", with tabs **Active N · Released in the last 90 days N** (PM, 2026-12-06), and a table of Account (masked) · Bureaus · What is blocked · Since (and Released on, in the Released tab). No staff names and no notes. Empty state: "No active blocks." Plus the same counsel line in muted text.

### UI acceptance criteria
- **UX-62.1** A case on a blocked account shows the purple block banner as the first element of the main column, with bureaus, scope, source in words, the since-date and "cannot be proposed as Verified".
- **UX-62.2** Queue rows for blocked accounts carry the text chip "Blocked account"; blocked-data alerts carry "Blocked data refurnished" and sort directly after ID-fraud rows.
- **UX-62.3** The record and release forms render for SUPERVISOR only; every control has a visible label; errors keep values with inline `role="alert"` messages; release needs both a reason (at least 10 characters) and a client reference.
- **UX-62.4** The handoff button on an ID-fraud case is disabled and lists missing IDENTITY_FRAUD steps, each linked to the manual-step form.
- **UX-62.5** The counsel line appears on the record form, the registry page and the client blocks panel; no page shows a computed block deadline.
- **UX-62.6** The client portal's "Active identity-theft blocks" panel lists the tenant's active blocks only, masked, with no staff names.

---

## R-60 Account status: status and dates

### Section layout (inside its category `<details>`)
1. **Field table first (the truth):**

**Cycles (PM, 2026-12-06):** every cycle in the disputed period is compared. The table headlines the **latest** cycle (as below), and under it lists only the other cycles with a Differs or No record result ("Also differs: Jul 2026 status, Aug 2026 status"), each linked to its timeline position. The timeline shows all cycles.

| Field | We report (SYNTH-CRA-1, Sep 2026 cycle) | Our record | Result |
|---|---|---|---|
| Status | Delinquent | Paid in full (since 14 Aug 2026) | **Differs** |
| Date opened | 1 Oct 2024 | 1 Oct 2024 | Matches |
| Date of first delinquency | 15 Jul 2026 | 15 Jul 2026 | Matches |
| Date closed | — | 14 Aug 2026 | **Differs** |
| Date paid | — | 14 Aug 2026 | **Differs** |

   - Status values come from the placeholder label table, with one footer line: "Status labels are placeholders until the Metro 2 mapping is verified."
   - Each "Our record" cell cites its evidence (status history entry, account record).
   - **DOFD row, special case:** when it differs, the row's Result reads "**Differs, never changed by the system**". Under the table, an amber note: "The date of first delinquency decides how long an item can be reported. The system escalates instead of correcting it; a supervisor decides, with counsel." No MODIFY button text ever offers a DOFD change.
   - **Policy-heavy events** (settled, charged off then paid, transferred or sold in the period, or a bankruptcy or settlement note) get an amber row note: "Settled on 2 Sep 2026, inside the disputed period: a supervisor decides." It links to the note or history entry.
2. **Status timeline (visual aid, `aria-hidden` SVG)** beside the table at 1366 and up, below it on narrower screens. There are two lanes on one date axis covering the account's life, with the disputed period shaded:
   - Lane "We report": coloured status bands for each furnished cycle.
   - Lane "Our record": status bands from the SoR history.
   - Date ticks (opened, DOFD, closed, paid) on each lane; a tick that differs between lanes gets a red outline on both.
   - Status band colours: current neutral grey, delinquent amber, closed or paid ink outline, charged off red. The band label sits inside the band when it fits and above it otherwise.
3. **Next to the month table:** when a case has both payment history and status, the status section's timeline uses the same month axis as the 24-month strip, so the two line up.

### Export: "Status and dates" section
After the payment history section. It contains the same field table (words, not chips), the DOFD note when it applies, the placeholder footer, and the evidence IDs per row. There is no timeline in the export; the table is the record.

### UI acceptance criteria
- **UX-60.1** The status section leads with a field table (status plus each date) showing reported value, our record with evidence, and result in words.
- **UX-60.2** A DOFD mismatch shows "Differs, never changed by the system" and the amber supervisor-and-counsel note; no control on the page offers to change DOFD.
- **UX-60.3** A policy-heavy event in the period shows an amber row note naming the event and date, linked to its source.
- **UX-60.4** The timeline is server-rendered SVG with no `style` attributes, is `aria-hidden`, and every fact in it is also in the table.
- **UX-60.6** The table headlines the latest disputed cycle and lists every other disputed cycle with a Differs or No record result; the timeline shows all cycles.
- **UX-60.5** The export has a "Status and dates" section with the same rows, the DOFD note when it applies, and the placeholder footer.

---

## R-61 Balance reconciliation

### Section layout: read it like a sum
1. **Headline line (generated):** "Reported $5,822 on 15 Sep. Our record $5,589. Ledger reconciles to our record. Difference to correct: $233 (payment of 9 Sep missing from the reported balance)."
2. **Reconciliation table** (each money value right-aligned, tabular figures):

| | Amount | Source |
|---|---|---|
| Last agreed balance, 15 Aug cycle | $5,822.00 | Aug 2026 cycle ↗ |
| Payment, 9 Sep | −$233.00 | Ledger T0024 ↗ |
| Late fee, — | $0.00 | |
| **Ledger sum at 15 Sep** | **$5,589.00** | |
| Our cycle record, 15 Sep | $5,589.00 | Sep 2026 cycle ↗ |
| **Ledger vs our record** | **$0.00 · reconciles** | |
| We report to SYNTH-CRA-1 | $5,822.00 | furnishing record ↗ |
| **Reported vs our record** | **+$233.00 · differs** | |

   - Amount past due gets the same three-line comparison (reported, our record, difference) in a second small table.
   - **When the ledger doesn't reconcile:** the "Ledger vs our record" row is red, "−$41.00 · our records disagree", and a red note follows: "The ledger and the cycle record disagree. The system never picks one; a supervisor decides." No MODIFY wording appears.
   - **Claims mapped to postings:** a consumer quote such as "I paid it off on 3 Aug" appears as a serif quote above the table, and the matching posting row is highlighted (teal tint) with "Matches the consumer's claim". If no posting matches: the amber row "No posting found for the claimed payment of 3 Aug", with the CLAIM_UNRESOLVED blocker linked to the R-54 manual-step form.
   - Tolerance: when it isn't zero, the footer reads "Differences under $0.50 are treated as equal (tenant setting)."
3. **No last agreed balance (PM, 2026-12-06):** "last agreed balance" is our record's balance at the last cycle before the earliest disputed month. If none exists (for example, the account opened inside the disputed period), the table isn't drawn. Instead, an amber panel says: "No cycle before the disputed period, so there is no agreed starting balance. Escalated: a record we need is missing." It shows the reported value and our cycle value side by side for reference only, with no difference row, and links to the R-54 manual-step form.
4. Long windows: more than 8 postings collapse into "12 more postings" `<details>`; the claimed posting and any posting the rule cited always stay visible.

### Export: "Balance" section
The same table in the same order, with evidence IDs per row and the generated headline line.

### UI acceptance criteria
- **UX-61.1** The balance section starts with a generated headline sentence naming reported, our record, the ledger result and the difference.
- **UX-61.2** The reconciliation table runs from the last agreed balance through each posting, the ledger sum, our cycle record and the reported value, with every posting cited and amounts right-aligned in tabular figures.
- **UX-61.3** A ledger that doesn't reconcile shows a red "our records disagree" row and note, and no correction wording.
- **UX-61.4** A claimed payment is shown as the consumer's quote, with its matching posting highlighted, or with an amber "No posting found" row linked to the manual-step form.
- **UX-61.5** More than 8 postings fold, except claimed and cited postings.
- **UX-61.6** The export's Balance section mirrors the table, with evidence IDs.
- **UX-61.7** With no cycle before the disputed period, the section shows the amber "no agreed starting balance" panel, with no difference row, and links to the manual-step form.

---

## Open questions for PM (answered 2026-12-06, folded in above)
1. **R-62:** Can a SUPERVISOR record a block from the registry page without a case (for example, a 605B notice that arrives outside any dispute)? I've designed for both entry points.
2. **R-62:** Should the client see blocks released in the last 90 days (a "Released" tab), or only active ones?
3. **R-60:** Which cycle is "reported status" taken from on a multi-month dispute: the latest cycle in the disputed period, or each cycle? I assumed the latest, with the timeline showing the rest.
4. **R-61:** Does "last agreed balance" mean the last cycle before the disputed period, or the last cycle the consumer didn't dispute? This changes the first row of the table.
