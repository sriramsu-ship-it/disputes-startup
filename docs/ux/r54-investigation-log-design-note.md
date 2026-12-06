# R-54 Investigation log: design note and UI acceptance criteria

UX designer, 2026-12-06. Spec: `docs/product/roadmap-2026-12.md` §4 R-54. Visual language: design canvas "Dispute desk UX review and design system" (board 2, design system v0.1; board 3, case review). Synthetic data only.

**Summary.** The log is a compact checklist that shows only exceptions by default. A one-line tally sits above the decision ("Required steps: 7 of 8 recorded, 1 missing"), and the full ordered list folds open. Approval blocks visibly before the click, with each blocker linked to its row and to the manual step form. Everything works without JavaScript: `<details>`, anchors and server-rendered states, so it fits the strict CSP.

## 1. Where it goes in `/ops/t/<tenant>/cases/<id>`

- **Main column, first panel**, above "Why the system proposed this". In the decision-first redesign (board 3) it sits directly under the sticky verdict bar, before Claim 1.
- **Decision panel (right rail)** gets a one-line tally with the blockers. The analyst never has to scroll to learn why Approve is unavailable.

## 2. Panel layout

```
Investigation steps                                   Required for payment history: 7 of 8 recorded
--------------------------------------------------------------------------------------------------
⚠ 1 required step is missing: Ledger window.  [Add a manual step]
  Exceptions (shown by default)
  #6  Free-text notes          System of record   Nothing found     —                 System · 1 Oct 15:00
  #—  Ledger window            System of record   Not recorded yet  Required          —
▸ Show all 14 steps
```

- **Heading:** "Investigation steps". Right side: "Required for <category>: N of M recorded" (plain words for the category).
- **Default view: exceptions only.** Rows whose result is Nothing found, Differs, Sources disagree or Couldn't check, plus missing required steps. When there are none, one line: "All 14 steps recorded. No exceptions." (A clean case costs one line of height.)
- **`<details>` "Show all N steps"** opens the full ordered list. Remember nothing between page loads; closed is the default.
- **Row (36 px, one line at 1366 px):** `#seq` · Step (plain words) · Source · Result chip · Evidence links · By and time. `detail` text shows on a second, muted line only when present.
- **Required steps** carry a small "Required" text tag (not colour alone).
- **Missing required step** renders as its own row at the end of the list: dashed top border, result "Not recorded yet", no seq number.

### Plain words (one label table in `views.py`, reused by export and client copy)

| step_type / source | Label |
|---|---|
| ACDV fields | Bureau request (ACDV) |
| attachment (each) | Attachment A1: consumer_letter.txt |
| SoR account lookup | Account record |
| ledger window | Ledger, 1 Jun to 30 Sep 2026 (the window) |
| payment profile | Reported payment history |
| structured notes / free-text notes | Servicing notes (structured) / Servicing notes (free text) |
| prior and repeat disputes | Earlier disputes on this account |
| claim extraction | Consumer's claims read from the letter |
| claim mapping | Claim CL-1 matched to records |
| rule evaluation | Outcome rule R-10 v1.0.0 |
| MANUAL_CHECK | Manual check: <source label> |

### Result chips (text always present; colour only where work follows)

| result | Chip text | Style |
|---|---|---|
| FOUND | Found | neutral grey |
| MATCH | Matches | neutral grey |
| NOT_APPLICABLE | Not applicable | plain muted text, no chip |
| NOT_FOUND | Nothing found | amber |
| MISMATCH | Differs | red |
| CONFLICT | Sources disagree | red |
| UNAVAILABLE | Couldn't check | red; if required, also a blocker |
| (missing required) | Not recorded yet | dashed outline, amber text |

Manual steps also carry the "Written by analyst" human chip (blue) and show user and role in By.

## 3. States

1. **All required recorded, no exceptions:** tally reads "Required for payment history: 8 of 8 recorded". Panel body is one line. Approve is enabled.
2. **Exceptions but nothing blocking** (for example Nothing found on free-text notes, which is not required or is required and recorded): exception rows show; Approve enabled.
3. **Blocked** (a required step missing or UNAVAILABLE):
   - Panel: amber callout at top, `role="status"`: "Approval needs 1 more step: Ledger window (Couldn't check). Add a manual step that records what you checked." Each step name is an anchor to its row.
   - Decision panel: the Approve button is rendered `disabled` with the same reason directly under it ("Blocked: 1 required step not recorded. See Investigation steps."). Never a grey button with no reason.
   - Server still enforces (AC-54.3); if a stale form posts anyway, the error banner names the step: "Approval refused: required step Ledger window is not recorded."
4. **Unblocked by a manual step:** the new row appears in place, the callout disappears, Approve re-enables, and a green `role="status"` notice confirms: "Manual step added. Required steps: 8 of 8 recorded."
5. **Rules proposed ESCALATED / EVIDENCE_MISSING:** same as 3, and the verdict text says "Escalated because the account record returned nothing", linking to the NOT_FOUND row.
6. **Read-only roles (AUDITOR):** panel and full list visible; no form; no Approve.

## 4. "Add a manual step" form

`<details>` directly under the panel callout (open by default when blocked; closed otherwise).

| Field | Control | Copy and rules |
|---|---|---|
| Covers | select, required when blocked | "Which required step does this record?" Options: the missing or Couldn't-check required steps, then "None, extra step". **Open question for PM, see §7.** |
| Source | select | Client servicing team · Client collections team · Document request · Other |
| Result | select | Found · Nothing found · Matches · Differs |
| What you checked and what you saw | textarea, 3 rows | Visible label; hint "At least 10 characters. This text appears in the audit record." Live count is optional (no JS needed); the server error says "Write at least 10 characters (you wrote 6)." |
| Evidence file (optional) | file input | "PDF, PNG or JPG, up to 10 MB. Synthetic documents only." Per R-33. |
| | button (secondary) | "Add step". Not primary: Approve stays the page's one primary action. |

- Labels sit above fields; no placeholder-only inputs.
- On error: a summary at the top of the form (`role="alert"`) listing each problem as a link to its field, plus inline text under the field; the form stays open and keeps the values.
- After success: redirect to `#step-<id>` so the new row is in view (PRG pattern).

## 5. Audit export (R-22) section "Investigation steps"

Directly after "Case summary", before "What we looked at".

- Lead sentence generated from the data: "14 steps recorded, 8 of 8 required for payment history. Nothing found in 1 source: servicing notes (free text). 1 step added by a person."
- Table: # · Step · Source · Result · Evidence IDs · By (SYSTEM, or staff ID and role) · When (UTC). Results as words, not chips. Manual-step text in full below its row.
- Line under the table: "Required-steps table: payment-history v1, placeholder, not verified (R-35)."
- Print: rows do not split across pages (`break-inside: avoid`); the header row repeats.
- **Client copy:** same table, account numbers masked to last 4, staff shown by staff ID and role only (Q16), no rule internals beyond what R-22 already shows.

## 6. Copy rules (R-51)

Use: "steps recorded", "required for this dispute type", "Nothing found", "Couldn't check".
Never: "investigation complete", "reasonable investigation", "compliant", "verified with the bureau", "sent". The required-steps table is always labelled "placeholder, not verified" wherever its name appears.

## 7. Open questions for PM

1. **Does a manual step satisfy a specific missing required step?** The spec gives MANUAL_CHECK a source but no link to the step type it covers. Without that link the server can't tell which blocker a manual step clears. Proposal: add `covers_step_type` (nullable) to the manual step, and count a required step as recorded when a MANUAL_CHECK with that `covers_step_type` exists.
2. **Can a manual step with result "Nothing found" clear a blocker?** Proposal: yes (the step was done and recorded), but the rules re-run and may still propose ESCALATED.
3. **Which steps are required but not applicable?** For "every attachment" on a case with no attachments, show "Not applicable: no attachments" and count it as recorded. Confirm.
4. **Who may add manual steps:** SPECIALIST and SUPERVISOR only (AUDITOR and CLIENT_VIEWER never)? Assumed yes.

## 8. UI acceptance criteria

- **UX-54.1** The investigation panel is the first panel in the case view's main column, and the decision panel shows the tally "Required for <category>: N of M recorded".
- **UX-54.2** With no exceptions and no missing required steps, the panel body is a single line, "All N steps recorded. No exceptions."; the full list is behind a closed `<details>`.
- **UX-54.3** Every row shows result as text from the label table; no raw enum (FOUND, NOT_FOUND, MANUAL_CHECK, SoR) appears anywhere on the page outside the audit-export view. Template test greps the rendered HTML.
- **UX-54.4** When blocked, the Approve button is rendered `disabled`, and the text under it names every blocking step; each name links to its row (`#step-...` or `#missing-<step_type>`).
- **UX-54.5** When blocked, the "Add a manual step" `<details>` renders open, with the Covers select pre-set to the first blocking step.
- **UX-54.6** Every form control has a visible `<label>`; no control relies on placeholder text; an invalid submit re-renders with values kept, a `role="alert"` error summary, and inline messages naming the field and the rule.
- **UX-54.7** After a successful manual step, the page lands on the new row, shows a `role="status"` confirmation, and the tally updates; Approve enables if nothing else blocks.
- **UX-54.8** The export's "Investigation steps" section follows "Case summary", starts with the generated lead sentence, and lists steps in `seq` order with result words, evidence IDs, actor and UTC time; the client copy masks accounts and shows staff ID and role only.
- **UX-54.9** No new inline `<script>` or `style=` attributes (CSP); keyboard order is callout links, rows, details toggle, form; focus ring visible on all.
- **UX-54.10** Rendered page and export pass the R-51 claim-safe scan; the required-steps table is labelled "placeholder, not verified" wherever it is named.
- **UX-54.11** At 1366×768, a clean case's investigation panel takes no more than 120 px of height, and a blocked case's callout and the Approve blocker are both visible without scrolling.
