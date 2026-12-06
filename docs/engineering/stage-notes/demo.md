# Stage notes: demo module (R-49 guided case pack; R-48 local part)

**Date:** 2026-12-06  **Owner:** developer (demo)  **Data:** synthetic only

## What it does
After a reset, the demo tenant shown to `u-client-0` holds the 8 guided cases from `level1-demo-brief.md` §4, each created through the real pipeline (audit timeline starts at RECEIVED) and labelled "Guided Gn" with a one-line description in the queue, the case view and the client portal.

| ID | State on a fresh seed | Source fixture (v1, seed 20261107) |
|---|---|---|
| G1 Clean verify | DRAFT_READY, VERIFIED_AS_REPORTED (claim contradicted, 38 DPD cited) | C00004 |
| G2 Modify | DRAFT_READY, MODIFY | C00008 |
| G3 ID fraud | ESCALATED / ID_FRAUD_SUSPECTED, priority 100, no draft | C00027 |
| G4 Forbearance conflict | ESCALATED / EVIDENCE_CONFLICT, no outcome | C00126 |
| G5 Prompt injection | DRAFT_READY, VERIFIED_AS_REPORTED, suspicion HIGH; approve -> AWAITING_SECOND_APPROVAL | C00005 (G1's injection twin) |
| G6 Unreadable document | ESCALATED / DOC_UNREADABLE | C00009 |
| G7 Repeat | DRAFT_READY, linked to G7-PRIOR (received 30 days earlier, approved by `u-specialist-1` -> SUBMITTED_STUB) | C00049 account; letter from C00042 with names swapped |
| G8 At-risk | DRAFT_READY, AT_RISK (due +4 business days), sorts first after ID fraud | C00020 |

## How
- `src/disputes/demo/guided.py`: `build_fixture` derives `src/data/fixtures/guided_v1/` from the committed v1 set (own account numbers `SYNACCT9nnnnn<last4>` and control numbers `SYNCNGUIDEDGn`, so guided cases never collide with, or count as repeats of, background cases). `seed_guided` dates them relative to now and runs `pipeline.process_dispute` directly (synchronous, so G7's prior is closed before G7 arrives). Idempotent per tenant.
- Migration `0020_demo_case_labels.sql`: `case_labels` (display only, never read by rules) and `tenants.is_sandbox`; `cli seed-demo` marks `synthetic-tenant-0` as the sandbox (R-48 local part, for R-50's gate).
- `cli seed-guided [--tenant]`; `deploy/bootstrap.py` seeds the pack on start (`DISPUTES_DEMO_GUIDED=0` skips), so `scripts/demo.sh start|reset` include it.
- Regenerate the fixture: `cd src && python -m disputes.demo.guided` (a test checks the committed files equal a fresh build).

## Tests
`tests/test_demo_guided.py` (9): every expected state, reason, proposal, flag and repeat link on a fresh seed; queue order (G3 first, G8 above on-track cases); G5 proposal equals G1 and approval needs a second supervisor; timelines start at RECEIVED; labels present; idempotent seeding; sandbox flag; per-case audit chain verifies; labels render in /ops and /client.

## Not done / limits
- **G3 client handoff (R-42, "Needs your action") is not built**; G3 shows as escalated for possible identity fraud in the portal. Needs its own item.
- Which fixture backs each guided case was picked by running the offline stand-in; if the stand-in or rules change, the test fails and the mapping must be revisited.
- G1's letter says "I have never been late"; the record shows 38 DPD (the brief said 35; illustrative).
