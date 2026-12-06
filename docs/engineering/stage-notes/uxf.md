# Stage notes: UX fixes UXF-1 to UXF-4

**Date:** 2026-12-06  **Owner:** developer  **Spec:** `docs/product/roadmap-2026-12.md` (UXF table), `docs/ux/uxf-chips-and-escalated-copy.md`. Synthetic data only.

| Item | What changed | Where | Test |
|---|---|---|---|
| UXF-1 | Finding chips read from the furnisher's side ("Our record holds", "Consumer is right: correct it", "Records can't tell"); months "Matches", "Differs", "No record". Colour only where work follows. Enums unchanged in the export | `web/views.py` (`FINDING_LABELS`, `MONTH_LABELS`), `ops_case.html`, `app.css` | `tests/test_uxf.py` |
| UXF-2 | Escalated case, specialist view: who holds it, plain reasons, "Triggered by" (lead reason, plain text only), next step per reason, bureau due date with "due today" / "N days left" in the due-date zone; audited note for the supervisor (`REVIEW_ACTION` NOTE); manual-step form opens for claim and evidence reasons or `?open=manual` | `views.escalation_panel`, `actions.add_note`, `ops_case.html` | `tests/test_uxf.py` |
| UXF-3 | R-42 client handoff, a case attribute (PRD §6.1 Q14): `client_handoffs` table (one open per case, history kept), auto-opened on ID_FRAUD_SUSPECTED routing, supervisor open (closed reason list; OTHER needs 10 characters) and close (CONTINUE to IN_REVIEW, or OUT_OF_SCOPE). Approve, second approval and "take for review" are refused while open. Portal: "Needs your action" list first (reason, bureau due date), status "Needs your action", R-40 period selector (default current month; every count and the case list filter by received date and reconcile) | `disputes/handoff.py`, migration `0040_client_handoffs.sql`, `workflow/pipeline.py` (`_auto_handoff`), `web/actions.py`, `web/portal.py`, `client_dashboard.html`, `client_case.html` | `tests/test_handoff.py` |
| UXF-4 | Account number masked to last 4 across /ops (header, ACDV panel, evidence); SPECIALIST, SUPERVISOR and AUDITOR reveal with one click, which writes `CASE_FIELD_REVEALED` (history "Account number shown") and is re-masked on the next load; ADMIN gets 403; client views never unmask | `ops_case.html`, `views.evidence_rows`, `app.py` | `tests/test_uxf.py` |

## Decisions and limits
- The deadline ruler now uses the due-date zone's local day (`views.local_today`), so the ruler and the escalated panel agree.
- `portal.dashboard()` and `portal.case_list()` default to all time when called directly; the `/client` page defaults to the current month. Existing portal tests ask for `?period=all` so they don't depend on the run date.
- The client's reply to a handoff travels outside the system (R-42 v1.2); the portal stays read-only.
- Demo `make_case(scenario="fraud")` opens the handoff the same way the pipeline does.
