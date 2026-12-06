# UXF-1 finding chip colours and UXF-2 escalated-case copy for specialists

UX designer, 2026-12-06.

## UXF-1 Finding chips (replace `.finding-*` rules in app.css)

The chips are from the furnisher's side. Colour appears only where work follows, and the words change too, because "Contradicted" and "Supported" read backwards to new analysts.

| finding enum | Chip text (label table) | CSS |
|---|---|---|
| CONTRADICTED | Our record holds | `background: var(--wash); color: var(--ink); border: 1px solid #b6c2cb` |
| SUPPORTED | Consumer is right: correct it | `background: var(--breached-bg); color: var(--breached)` |
| NOT_ADDRESSABLE | Records can't tell | `background: var(--atrisk-bg); color: var(--atrisk)` |

Month comparison chips get the same rule: MATCH "Matches" (neutral), MISMATCH "Differs" (red), NO_DATA "No record" (amber). All pairs measured at 5.6:1 or better. The enum stays in the audit export.

## UXF-2 Escalated case, specialist view (decision panel)

Replace "No actions are available in this state." with the following, rendered server-side:

> **With a supervisor**
> Escalated on 5 Oct, 10:02 by the system: **Possible identity theft**. The consumer's letter says the account was opened without their knowledge.
> **Next step:** a supervisor reviews it and either hands it to the client (identity theft cases go to the client's fraud team) or returns it to you with a decision. Bureau due date 22 Oct (12 days).
> [Add a note for the supervisor] [Add a manual step]

- The first line names the holder: "With a supervisor", or "With S. One (supervisor) since 6 Oct" once taken.
- The reason in plain words (label table), then one sentence of evidence where the pipeline has one: the quote, or the record that conflicts. Link to it.
- The next step per reason (one line each in the label table): identity theft → "goes to the client's fraud team"; breached → "a supervisor decides today"; claim needs a finding → "add a finding or a manual step, and the supervisor approves"; intake problem → "a supervisor checks the request with the bureau"; more than one issue → "a supervisor splits or decides it".
- Forms: "Add a note for the supervisor" (textarea, at least 10 characters, audited, shown in history) and the R-54 "Add a manual step" form. Both are secondary buttons; there is no primary action in this state.
- Copy rule: never "No actions"; always say who holds the case and what happens next.
