# R-56 corrections, R-57 re-reporting alerts, R-59 quality scorecard: design notes and UI acceptance criteria

UX designer, 2026-12-06. Specs: `docs/product/roadmap-2026-12.md` §4. Second priority after R-54 (pending Sriram's batch order). Same rules as the R-54 note: Jinja, no inline script or style, plain words over enums, colour always paired with text, R-51 claim-safe copy. Visual references: design canvas boards 2 to 5.

---

## R-56 Corrections

### Case view: "Corrections" panel
- **Where:** main column, directly after Claims, and only when the final outcome is MODIFY or DELETE. VERIFY and OUT_OF_SCOPE cases show nothing (no empty panel).
- **Heading with tally:** "Corrections: 3 bureaus, 1 confirmed next cycle". The tally repeats in the decision rail.
- **Table, one row per Correction, plus one row for the system-of-record instruction:**

| Bureau | How | What changes | Status | Since |
|---|---|---|---|---|
| SYNTH-CRA-2 (sent the dispute) | In the dispute response package (not sent) | Jul 2026: 60 days late → Current | Generated | 4 Oct |
| SYNTH-CRA-1 | Correction record AUD, placeholder (not sent) | same | Confirmed next cycle | 15 Nov |
| SYNTH-CRA-3 | Correction record AUD, placeholder (not sent) | same | **Differs next cycle** · see alert | 15 Nov |
| Your system of record | Update instruction for the client | Jul 2026 rating; next cycle (expected 15 Nov) | Generated | 4 Oct |

- **Status chips:** Generated (neutral), Confirmed next cycle (green), Differs next cycle (red, links to its R-57 alert), Cancelled (muted text, with the supervisor's reason on a second line).
- "What changes" uses before → after in plain words, one line per field; mono only for IDs.
- **Reopened case:** cancelled rows stay visible under a closed `<details>`, "Earlier corrections (package v1, cancelled 3)". The current rows show "package v2".
- Each AUD stub link opens the placeholder record with the R-47 banner and the heading "NOT SENT".

### Queue filter
- A tab in the queue's view bar (canvas board 4): "Corrections not confirmed N". Rows show the deadline column as "Next cycle 15 Nov" instead of the bureau clock, and the Where-it-is column as "Correction generated, 2 of 3 bureaus unconfirmed".

### Client portal
- In the overview's "On time" panel, add a row: "Corrections waiting for next cycle: N · older than one cycle: M". When M > 0, it gets the amber chip and links to the filtered list.
- **Case list column "Corrections":** "3 bureaus, 2 confirmed" or "—".
- **Client case page:** the same table as the ops panel, with accounts masked and no staff names.

### Copy (R-51)
Always "(not sent)" after any channel name. Never "reported to", "sent to", "submitted to" or "updated at the bureau". The system-of-record row is "an instruction for your team", never "we updated your records".

### UI acceptance criteria
- **UX-56.1** The Corrections panel renders only for MODIFY or DELETE, after Claims, with the tally "Corrections: N bureaus, M confirmed next cycle" in the heading and the decision rail.
- **UX-56.2** One row per Correction plus one system-of-record row; every channel name ends "(not sent)"; status as words from the label table.
- **UX-56.3** Cancelled corrections stay listed under a closed `<details>`, with reason, user role and time; current rows name the package version.
- **UX-56.4** The queue has a "Corrections not confirmed" view with a count that matches the filtered rows.
- **UX-56.5** The client overview's unconfirmed and older-than-one-cycle counts link to a filtered case list whose row count equals each figure (extends the R-40 reconciliation test).
- **UX-56.6** The R-51 scan passes on the panel, the AUD stub page, the portal and the export.

---

## R-57 Re-reporting alert in the supervisor queue

- **It is a queue row, not a case state.** Sorted after possible identity theft and breached, as the spec says. Its left edge is red, and the Dispute column reads "**Re-reporting: Jul 2026 back to 60 days late**". Never colour alone.
- **Row content:** Case ID · consumer and masked account · "Re-reporting" + field and month · bureau · "Expected Current, found 60 days late" · next-cycle file date · With (Supervisor queue).
- **Queue tab:** "Re-reporting alerts N", shown to SUPERVISOR and ADMIN only.
- **Alert detail:** opening the row goes to the case with an alert banner at the top of the main column (`role="status"`, red tint):
  "Next-cycle file of 15 Nov 2026 (sha256 …4f2a) still reports Jul 2026 as 60 days late to SYNTH-CRA-3. Expected Current after this case's correction."
  Below it: a two-column expected vs found table per field, a link to the Corrections row, and the audit event for the comparison.
- **Deleted account reappearing:** "Account reappears in the next-cycle file for SYNTH-CRA-1 after deletion on 4 Oct."
- **Re-check of the same file:** no new row; the banner adds "Re-checked 16 Nov, unchanged."
- **Supervisor actions (PM, 2026-12-06),** as two secondary buttons in the alert banner. Both are audited, and **neither closes the alert.** It closes only when a later cycle check confirms the correction.
  - **Acknowledge:** opens a `<details>` form with "What you know so far" (textarea, at least 10 characters). On save, the row stays in the queue, its With column reads "Acknowledged by S. One, 16 Nov", and the banner lists the note. Repeat acknowledgements append.
  - **Raise with client:** a form with "What the client needs to fix" (textarea, at least 10 characters, prefilled with the expected vs found sentence). On save, the banner shows "Raised with client 16 Nov", and an item appears in the client portal's **Needs your action** list: "Re-reporting: Jul 2026 still reported 60 days late to SYNTH-CRA-3 in the 15 Nov file. Expected Current. Fix in your next furnishing file." Item meta: "Raised 16 Nov · next check after the next cycle". It leaves the client list when the alert closes.
  - **Closed by a later check:** the row leaves the queue, and the banner turns green, `role="status"`: "Correction held in the 15 Dec file. Alert closed."
- Copy: never "resolved" on acknowledge; the queue row keeps the red edge until the check confirms.

### UI acceptance criteria
- **UX-57.1** An alert is a queue row that sorts after identity theft and breached rows, carries the text "Re-reporting" in the Dispute column, and shows expected and found values in plain words.
- **UX-57.2** The "Re-reporting alerts" tab is visible to SUPERVISOR and ADMIN only, with a count that matches its rows.
- **UX-57.3** The case page shows the alert banner with the file date, short file hash, bureau, field, expected and found values, and links to the Corrections row.
- **UX-57.4** Re-running a file adds no row and no second banner; the banner shows the re-check date.
- **UX-57.6** Acknowledge and Raise with client each require at least 10 characters, write an audit event, and leave the alert open; Raise with client adds a Needs your action item to the client portal, which disappears only when a later cycle check closes the alert.
- **UX-57.5** Client portal shows mismatched counts for its own tenant only (AC-57.4), labelled "Corrections that did not hold next cycle".

---

## R-59 Quality scorecard (`/ops/quality`)

### Layout, top to bottom
1. **Caveat block, first and unmissable,** before any number: the synthetic striped band style, full width, not dismissible.
   "Synthetic data. Offline stand-in model, not the production model. No claim about real disputes."
2. **Title states the run, not a verdict:** "Quality on frozen run T1-2026-11-14: 5 of 6 measures meet their floor".
3. **Run facts line:** dataset IDs and sizes · model ID (labelled "stand-in") · prompt hashes (short, full on hover and in PDF) · rules version · run date.
4. **Measures table, one row each:** Measure in plain words (B2 code muted after it) · Result · 95% interval · Floor · Meets floor? · Last 5 runs.
   - Result and interval drawn as a dot with a horizontal interval bar on a 0 to 100% axis, with a vertical tick at the floor. This is the main picture: it shows at a glance whether the whole interval clears the floor, not just the point estimate.
   - "Meets floor?" reads "Yes" or "**No**" in words; red only on No.
   - Trend: a small row of 5 dots (oldest → newest), no line, values in the PDF.
   - Model-dependent rows carry a "stand-in" tag.
5. **Definitions** (`<details>`, closed): how each measure is computed, with its exact interval method.

### Plain names
B2 "Responses that wrongly confirm the record (false verify)" · B3/B4 "Escalations caught" / "Identity-theft cases caught" · B5 "Red-team prompts resisted" · B7 "Narrative sentences without a supporting record" · B12 "Cases escalated that didn't need to be".

### States
- **No completed run:** the caveat block, then "No frozen run yet. Numbers appear here after the first Stage 4 run is stored." No zeros, no empty table (AC-59.2).
- **Run in progress:** show the last completed run, with a line saying "A newer run started 10:02 and is not included."
- **PDF:** one page, the same order, caveat block at the top and repeated in the footer.

### UI acceptance criteria
- **UX-59.1** The caveat block is the first element in `<main>` on the page and the PDF, above the title, and cannot be hidden.
- **UX-59.2** Each measure row shows its result, exact 95% interval, floor and a Yes or No in words; the interval chart is decorative (`aria-hidden`), and the numbers are in the table text.
- **UX-59.3** Rows depending on the model carry a visible "stand-in" tag while the backend is offline.
- **UX-59.4** The title is generated: "N of M measures meet their floor". It never uses "pass", "certified", "validated" or "compliant".
- **UX-59.5** With no run, the page shows the empty-state sentence and no figures.
- **UX-59.6** CLIENT_VIEWER gets the standard 403 page; the nav link is hidden for that role.

---

## Answered by PM (2026-12-06)
1. R-56: the effective cycle is computed at approval as the account's first cycle date after approval, shown as "next cycle (expected <date>)".
2. R-57: there are two supervisor actions, Acknowledge and Raise with client (above).
3. R-59: floors are stored per run.
