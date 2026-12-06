# R-55 Furnishing record per CRA (mock SoR)

Spec: `docs/product/roadmap-2026-12.md` §4 R-55 (AC-55.1 to AC-55.3). Synthetic only.

## What was built
- `synthgen/furnishing.py`: one furnishing record per SoR account: `furnished_to` (subset of the
  synthetic CRAs) and the values furnished per cycle (rating, balance, status placeholder,
  compliance-condition-code placeholder) for the last 12 cycles. Mix config `DEFAULT_MIX` =
  70% three CRAs, 20% two, 10% one. Every CRA that sent an ACDV for the account is always added.
- Written as `sor_furnishing.jsonl` next to `sor_accounts.jsonl` by both generators (`write_set`,
  `write_set_v1`). The guided pack (`disputes.demo.guided.write_fixture`) copies each account's record
  from the background fixture it was built from (the platform never imports synthgen). Schema
  `synthgen/schemas/sor_furnishing.schema.json` (`synthetic: const true`, `schema_status: placeholder`).
- Contract: `SystemOfRecord.get_furnishing(account_number)` returns the record with `by_cra`
  = {cra: [cycle values]}, or None. `MockSystemOfRecord` reads the sibling file when it exists.
- Evidence `EV-FURNISHING` (hash and retrieval time like every item): CRAs furnished, the
  requesting CRA, whether it is furnished, and per CRA the cycles in the disputed window (±2).
- Investigation step `FURNISHING_RECORD` (R-54): FOUND, MISMATCH when the requesting CRA is
  not in `furnished_to`, NOT_FOUND when there is no record. Added to the PAYMENT_HISTORY
  checklist (table 0.2.0, `verified=false`). NOT_FOUND counts as recorded, so it does not block
  approval; it shows as an exception in the case view.

## Decisions and deviations (flag to PM)
- **CRA labels (PM ruling 2026-12-06):** keep `SYNTH-CRA-1..3`; the spec's bureau names were illustrative.
  R-56 AUD stubs and portal copy use the same labels; the label-to-CRA mapping goes in one
  reference table (verified=false) so a pilot can swap in real CRA identifiers.
- **Values stored once:** a furnisher sends the same data to each CRA, so the file stores the
  cycles once and the contract expands them per CRA. Storing three copies made the T1 file 12 MB.
- **Existing data unchanged:** `acdvs.jsonl`, `sor_accounts.jsonl` and `labels.jsonl` are
  byte-identical; only manifests gain the new file hash (seed20261019_n200, v1_seed20261107_n200,
  t1_frozen_v1). Evidence hashes for existing items do not change.
- Not regenerated: T2 red-team, T3 and the Stage 0 trial sets have no furnishing file; their
  cases log FURNISHING_RECORD as NOT_FOUND. Add when R-56 needs them.

## Tests
`src/tests/test_furnishing.py` (determinism, schema, sending-CRA coverage on every committed set,
mix, contract, evidence item and step, NOT_FOUND without a file).
