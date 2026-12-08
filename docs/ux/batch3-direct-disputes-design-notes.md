# Batch 3 design notes: direct disputes (R-63 to R-66)

UX designer, 2026-12-08. Spec: roadmap §4c. Same constraints as before (Jinja, strict CSP, plain words, colour plus text, R-51, counsel flags). One short note per item, in build order.

## 1. Channel badge (R-63), first
- **Badge:** a small outlined tag, never a status colour. "ACDV" (ink outline) or "Direct" (teal outline, teal text). Channel is a fact, not a risk, so it stays out of the status palette.
- **Queue:** in the Case cell after the ID, for example "ST0-… · Direct". Add a queue view tab "Direct disputes N". The Deadline chip works as today; a Direct case's due date comes from the deadline table.
- **Case header:** after the state chip: "Direct · received by mail scan 2 Dec" (the intake route in words: mail scan, upload or email). Replace "Control number" with "Our reference" on Direct cases, since there is no ACDV control number.
- **Portal:** a Channel column in the client case list, and a period filter chip "Direct only".
- **Export:** "Channel: Direct dispute (Reg V 1022.43), received by mail scan on 2 Dec 2026" in the case summary.
- **Deadline wording on Direct cases:** "Due 1 Jan (placeholder 30 days, not verified)". The table's `verified=false` shows wherever the due date is explained (the ruler's tooltip line and the export), not on every chip.
- **UX-63.1** The channel tag appears on the queue, case header, portal list and export, as an outlined tag with the word. **UX-63.2** Direct cases show "Our reference" instead of "Control number" and name the intake route. **UX-63.3** Wherever a Direct due date is explained, it carries "placeholder, not verified".

## 2. Cross-channel linked case, side by side (R-66 match), second
- **Banner** at the top of the main column (neutral ink outline, not a warning): "Linked to ST0-20261105-00004 (ACDV, SYNTH-CRA-2, received 5 Nov): same account, same category, within 90 days. [Compare]".
- **Compare view** `…/cases/<id>/compare/<other>`: two columns with the same row order, so differences line up:

| | This case (Direct, 2 Dec) | Linked case (ACDV, 5 Nov) |
|---|---|---|
| Disputed | Payment history, Nov 2026 | Payment history, Nov 2026 |
| Consumer's claim | quote (serif) | quote (serif) |
| Documents | 2 (bank statement, letter) | 1 (letter) |
| Outcome | — (open) | Verified as reported, 12 Nov |
| New information? | **Bank statement not in the earlier case** | |

   - The "New information?" row is generated: it lists documents or claims in this case absent from the linked one, or reads "None found". This row is what feeds the SUBSTANTIALLY_SAME proposal, so a reviewer can see why it was proposed.
- **Investigation panel:** the prior-disputes step links to the linked case and reads "1 linked case (ACDV, 5 Nov)", in place of "None on file".
- **UX-66.3a** Linked cases show a banner with the other case's channel, bureau, date and match basis, and both cases link to each other. **UX-66.3b** The compare view lines up rows and generates the "New information?" row.

## 3. Sufficiency panel (R-64), third
**Where:** first panel in the main column on Direct cases, above the investigation steps. Once the determination is SUFFICIENT and confirmed, it collapses to one line: "Sufficient: all four required elements present."

**Layout:**
- Heading: "Is the dispute complete enough to investigate? (Reg V 1022.43(d))"
- **Four rows, always these four and only these four** (UX for AC-64.4):
  1. Account identified: Met, "account ending 0001 in the letter, line 2" (quote link)
  2. Name and address or phone: Met
  3. What is disputed and why: **Missing: says November is wrong but gives no reason**
  4. Supporting documents reasonably required: Not needed for this claim, or Missing
  Each row shows Met or Missing (or Not needed) as a word chip, with the evidence quote or the reason.
- **Proposed determination:** one line in words with its chip. "Proposed: **Incomplete**, missing what is disputed and why." The four outcomes read: Complete, investigate · Incomplete · Same as an earlier dispute (links to the compare view) · Exception: <name>, e.g. "prepared by a credit repair organization".
- **Identity theft:** if the letter carries a fraud signal, the panel shows "Identity-theft signals: routed to the identity-theft process, never treated as frivolous", and no determination controls.

**Supervisor confirm or override** (SUPERVISOR only; specialists see "Waiting for a supervisor to confirm"):
- A `<details>`, open by default for supervisors: "Confirm or change the determination".
- Radio: Confirm "Incomplete" · Change to: Complete, investigate / Same as earlier / Exception (with a select of named exceptions).
- Reason, a textarea of at least 10 characters with the hint above it. Required for every non-Complete confirmation and for any override.
- Button: "Confirm determination" (secondary). Approve stays hidden until the determination is confirmed.
- After confirming, the panel shows "Confirmed by P. Iverson (supervisor), 8 Dec 10:14: <reason>", plus the notice clock (below).

**Notice clock** (only for confirmed Incomplete or Same as earlier):
- The same ruler as the case deadline, with its own label: "Notice to the consumer due 15 Dec (5 business days from 8 Dec 10:14; placeholder, not verified)". The chip reads "Notice due in 3 business days", then "Notice overdue · 1 business day".
- The queue's Deadline cell shows the **earlier** of the notice clock and the case due date, with its label ("Notice due 15 Dec").
- **Exception:** "Exception recorded: prepared by a credit repair organization. A notice draft exists; a supervisor may withdraw it with a reason (counsel item)." Shows a "Withdraw notice draft" `<details>` with a reason field.

**UX-64.1** The panel lists exactly the four (d) elements, each with Met, Missing or Not needed in words plus a quote or reason; nothing else is ever listed. **UX-64.2** The proposed determination is labelled "Proposed" until a supervisor confirms it; specialists see no confirm controls. **UX-64.3** Confirming or overriding needs a reason of at least 10 characters (hint above, value kept on error, inline alert). **UX-64.4** After a confirmed Incomplete or Same-as-earlier, the notice clock shows on the case and in the queue Deadline cell (the earlier deadline wins), with "placeholder, not verified". **UX-64.5** A fraud-signal letter shows the identity-theft routing line and no determination controls.

## 4. Notice and results-letter stub pages (R-64, R-65)
- The same pattern as the AUD stub: the striped demo band, then a large "NOT SENT" heading, then the "Counsel review required: template not reviewed" line.
- **Letter body** in serif (it is words going to a person), set as a letter: our name block (synthetic), date, consumer name and address (synthetic), body, sign-off. Each body sentence keeps its source chip and citations on hover, as in the narrative (R-12).
- **Side panel facts:** Type (Incomplete-dispute notice / Results letter) · Case · Version · Generated · Due by (notice clock or case due date) · **Proof of sending: placeholder (not sent)**, as a visible empty field, since the export must show where real proof would sit.
- **Notice:** lists the missing (d) elements in plain words, matching the panel exactly. **Results letter:** outcome in words, the corrections in plain words ("Nov 2026: 30 days late → Current"), and the bureaus that will receive corrections (all with "(not sent)").
- Copy (R-51): never "we have sent", "you will receive" or "we have notified the bureaus"; use "This letter would tell the consumer…" only in our own UI framing, never in the letter body.
- **UX-65.1** The stub pages carry the demo band, the NOT SENT heading, the counsel line and the proof-of-sending placeholder. **UX-65.2** The notice's missing elements match the sufficiency panel word for word. **UX-65.3** The results letter states corrections in plain words, and its version and date show against the due date (BREACHED flagged).

## 5. Flag-missing and flag-left-on alerts (R-66), last
- Reuse the R-57 alert row. Dispute column wording:
  - "**Dispute flag missing:** SYNTH-CRA-2 in the 3 Dec file, while the direct dispute is open"
  - "**Dispute flag left on:** SYNTH-CRA-1 in the 3 Dec file, after the dispute closed on 20 Nov"
- Banner on the case: expected vs found ("Expected: flag present (placeholder code XB). Found: no flag."), file date and hash, the same Acknowledge and Raise with client actions, and the client item "Add the dispute flag for account ••••0001 to SYNTH-CRA-2 in your next file" (or "Remove the dispute flag…").
- Compliance-condition codes appear only as "placeholder code XB" with the label "not verified"; the words lead.
- **UX-66.1** Flag alerts use the R-57 row and banner pattern, with wording that names the bureau, the file date and the case state (open or closed on a date). **UX-66.2** One row per bureau; the client item says what to add or remove in words.

## 6. Contact block, follow-up correspondence and the extension (PM answers, 2026-12-08)
- **Contact block in the case header (Direct only):** "Consumer: Pat Example · Springfield, IL", with phone and street masked ("•••• Main St", "(•••) •••-12") behind the same audited **Show** reveal as account numbers (UXF-4). The client portal shows initials only ("P. E."). The notice stub shows the full synthetic block.
- **Follow-up before close:** a "Correspondence" panel directly under the sufficiency panel lists each item in date order: "Letter, 2 Dec (original)" · "**New: letter and bank statement, 9 Dec**". The newest item gets a teal "New" tag until a reviewer opens it. Arriving correspondence re-runs the sufficiency check, and the panel shows "Re-checked after 9 Dec correspondence".
- **Extension control** (SPECIALIST or SUPERVISOR, open cases only), as a `<details>` in the decision rail, "Record the extension for new information":
  - Which correspondence (select, newest first) · "What new relevant information it adds" (textarea, at least 10 characters, hint above) · button "Record extension" (secondary).
  - The control is offered only when correspondence arrived before close and no extension is already recorded. Once recorded: "Extension recorded by S. Okafor, 9 Dec: <reason>. Due date moved from 1 Jan to 16 Jan (placeholder 15 days, not verified)". The deadline ruler redraws, and history shows the old and new due dates.
- **Follow-up after close:** a new linked case, shown with the §2 banner. Its sufficiency panel's "Same as earlier?" row links to the compare view.
- **UX-66.4** Direct case headers show name, city and state, with phone and street masked behind the audited Show; the client sees initials only. **UX-66.5** Correspondence received before close is listed in date order, with the newest item tagged until opened, and triggers a visible re-check. **UX-66.6** The extension control needs a selected correspondence item and a reason of at least 10 characters, appears at most once per case, and shows the old and new due dates with "placeholder, not verified".

## Open questions for PM (answered 2026-12-08, see §6)
1. Does the case header show the consumer's contact block (from the direct letter), or only on the notice stub? I assumed the header shows name only, with the full block on the stub.
2. If the consumer later supplies the missing element, is that a new case or a resumption of the same one? The panel design assumes the same case, with a "New information received" row that restarts the check.
