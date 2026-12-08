# Batch 4 design notes: R-68 similar-letter clusters, R-67 ownership and identity match

UX thread, 2026-12-08. Source spec: roadmap §4d (PR #54). Follows design system v0.1 and the UXF-1/UXF-4/UXF-5 rules (plain words, colour always with a word, audited reveal). Build order as specced: R-68 first.

## R-68 Similar letters (template, mass and credit-repair)

**Design risk to manage:** a tag on a case can prime the analyst to skim or dismiss it. The spec says a tag never changes the investigation (AC-68.2), so the UI must not imply that it does. Tags are information, not a verdict.

**UX-68.1 Words and colour.**
- TEMPLATE_CLUSTER is labelled **"Similar letters (14)"**. The number is the cluster size.
- CRO_SUSPECTED is labelled **"May be from a credit repair company"**, followed by "(placeholder markers, not verified)" wherever the reason is shown.
- Both use the neutral chip (ink-2 on grey), never red, amber or the fraud purple. Never use "template", "mass", "credit washing" or "suspected" in analyst-facing or client-facing text.

**UX-68.2 Queue.**
- The tag shows in the row's tag area, after the clock and status chips.
- Add a filter "Similar letters" and a "Group by similar letters" toggle. Grouped mode shows one header row per cluster ("Similar letters · 14 cases · first 2 Dec, last 8 Dec") with the members under it, still in due-date order.
- Clustering never changes default sort, priority or due dates.

**UX-68.3 Case page.**
- Put a one-line note under "What was compared", visible to SPECIALIST and SUPERVISOR: "14 letters to this client in the last 30 days are at least 85% alike (placeholder threshold). Each item is still investigated on its own."
- SUPERVISOR also gets a link "See the group".
- For DIRECT cases with CRO markers, add: "May be from a credit repair company: letterhead 'XYZ Credit Solutions' (placeholder markers, not verified). The system proposes an exception; a supervisor confirms." This ties to R-64's EXCEPTION proposal and never auto-applies.
- ACDV cases never show exception wording.

**UX-68.4 Every item is accounted for (AC-68.4).**
- The claims section header states coverage: "7 items in the letter · 7 claims · 5 with a finding, 2 escalated".
- If the count of items differs from the count of claims (it shouldn't), show a red "Item without a claim" row, and do not let the case close.

**UX-68.5 Supervisor group view** (`/ops/clusters`, SUPERVISOR only).
- Table columns: Group (mono ID), Letters, First seen, Last seen, Channels ("ACDV 9 · Direct 5"), Outcomes, Credit-repair markers.
- Outcomes are numbers with words ("Verify 6 · Modify 3 · Escalated 5"). A small stacked bar is optional and must sit next to the numbers, never replace them.
- Default sort: Letters, descending. Filter by period.
- The group detail page shows the shared text once (serif, the consumer's words) with differing passages marked with `<mark>`, then the member cases as queue rows.
- Purpose line at the top: "Groups help you spot repeated letters. They never change how a case is investigated."

**UX-68.6 Client portal.**
- One tile in the period summary: **"Letters that look alike: 42 in 5 groups this month"**, with the previous period for comparison.
- No consumer text, names or case IDs. No credit-repair wording on the portal in this batch, because it's an unverified signal and could read as an accusation of a third party. Flag to PM and counsel if the client wants it.

**UI acceptance criteria (R-68)**
- UI-68.a The tag chips use the neutral style and the exact labels in UX-68.1. A test asserts the CSS class and that no red, amber or fraud class is used.
- UI-68.b The queue's default order is identical with and without clustered cases (fixture test).
- UI-68.c The case note includes "Each item is still investigated on its own" whenever a cluster tag is present.
- UI-68.d The claim coverage line shows items, claims and findings, and an item without a claim blocks close with the reason stated.
- UI-68.e `/ops/clusters` returns 403 for SPECIALIST and CLIENT_VIEWER. The portal tile renders no consumer text (template test).

## R-67 Ownership: identity match and holder role

**UX-67.1 Identity-match table** (new case section "Is this the consumer's account?", placed right after "What was compared").

| Identifier | Weight | Bureau sent | Our record | Result |
|---|---|---|---|---|
| SSN last 4 | Strong | •••• Show | •••• Show | Differs |
| Date of birth | Strong | •• ••• •••• Show | •• ••• •••• Show | Matches |
| Name | Supporting | M. R•••• Show | M. R•••• Show | Matches |
| Address | Supporting | Columbus, OH Show | Matches a previous address (2019–2022) | Matches |

- Results use the UXF-1 month-chip words: Matches (neutral), Differs (red), No record (amber).
- **The result is readable without revealing anything.** That's the point of masking: the analyst rarely needs the values.
- Show reveals one row (both columns) at a time. It's audited per UXF-4 and logs who, when and which identifier. CLIENT_VIEWER sees results only, with no Show.
- The address row names which history entry matched ("current" or "previous, 2019–2022"), or "None of 3 addresses on file match".
- Headline sentence above the table: "Both strong identifiers must match before the system can propose Verify. SSN last 4 differs."
- The "Strong" and "Supporting" weights get a one-line legend under the table.

**UX-67.2 Holder role.**
- Header, next to the account: "Holder: Individual", "Joint", "Authorized user" or "Co-signer", with "(placeholder roles, not verified)" in the section footnote.
- The section lists all holders on the account (masked names, role), and marks which one the consumer was matched to, or "Not matched to any holder".

**UX-67.3 Escalation states** (Decision panel "With a supervisor" block, amber, in the same pattern as UXF-2):
- OWNERSHIP_MISMATCH, chip **"Identity doesn't match"**. Panel: "SSN last 4 differs from every holder on this account. This may be a mixed file. If the outcome is deletion, a second approver is needed." Avoid "not the same person" and "fraud" (it may be a CRA mixed file).
- OWNERSHIP_POLICY, chip **"Client policy decides"**. Panel: "The consumer is an authorized user on this account. Your client's policy decides what happens next."
- Precedence: if a fraud signal fires (R-07/R-62), the fraud state owns the panel and its purple styling. The identity table still shows, and the ownership reason is listed second under Escalation reasons.
- No Verify narrative or draft is shown for these states (AC-67.3). Where the draft would be, show: "No draft: identity must be settled first."

**UX-67.4 "What was compared" gets an Identity row.** Example: "4 identifiers: SSN last 4 differs; DOB, name, address match", with the result "Differs" (red), open by default.

**Question for PM:** can a supervisor choose Verify through Edit decision while a strong identifier differs or has no record? I recommend that the UI allows it only with a typed reason and a second approver, the same as deletion, and shows "You are verifying with SSN last 4 not matching" above the button. Please confirm or rule.

**UI acceptance criteria (R-67)**
- UI-67.a Every identifier value is masked on first render for every role. Reveal is per row, SPECIALIST and SUPERVISOR only, and writes an audit event (AC-67.4).
- UI-67.b The result chips render without any reveal. A test asserts no unmasked identifier is in the initial HTML.
- UI-67.c The holder role is in the header and the holders list. The matched holder is marked, or "Not matched to any holder" is shown.
- UI-67.d The OWNERSHIP_MISMATCH and OWNERSHIP_POLICY chips and panel copy match UX-67.3. The mismatch panel names the identifier and the second-approval rule.
- UI-67.e When a fraud signal and an ownership reason are both present, the fraud styling and panel win and both reasons are listed.
- UI-67.f For the ownership escalation states, no Verify narrative or draft is rendered.
- UI-67.g The export shows the identity table with masked values and results, and no reveal option.
