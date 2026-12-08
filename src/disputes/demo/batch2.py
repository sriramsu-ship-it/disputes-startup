"""Batch 2 guided cases G9-G12: account status, balance and a three-category case. ALL SYNTHETIC. OWNER: demo.

Same two halves as `demo.guided` (R-49):
1. `synthgen.guided_b2.build_fixture()` (moved out of the platform package, which must never import
   `synthgen`) derives the pack, deterministically, from the batch 2 synthetic strata
   (`synthgen.status`, `synthgen.balance`; seed 20261208). Each case gets its own account number (prefix
   ``SYNACCT9``, numbers 9-12, never a background or G1-G8 account) and control number. The letters are
   written here, in plain words, so the offline letter reader classifies each case as its dispute codes
   say (a stratum letter that mentions a late payment would read as payment history and escalate as a
   class conflict, which hides the screen the case is meant to show). The SoR accounts carry the synthetic
   identity fields (`synthgen.status.add_identity_fields`). Committed under ``data/fixtures/guided_b2_v1``
   (the deployed image has no `synthgen`); `tests/test_batch2_wiring.py` checks the committed files equal a
   fresh build.
2. `seed_batch2(conn, tenant_id=..., now=...)` puts the pack into a tenant through the real pipeline, with
   a "Guided" label per case. Idempotent: a tenant that already has the G9 label is left alone.

| ID | Scenario | Expected |
|---|---|---|
| G9  | status: our date of first delinquency differs from the furnished one | ESCALATED, EVIDENCE_CONFLICT (R-60.DOFD_MISMATCH) |
| G10 | status: furnished "Current", our record "Paid in full" | MODIFY of account status |
| G11 | balance: a payment posted before the cycle date is missing from the furnished balance | MODIFY of current balance |
| G12 | payment history + account status + balance on one account; only the balance differs | MODIFY of current balance |
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from pathlib import Path

from disputes.demo.guided import LABEL_GUIDED, SEED_ACTOR, _dated, _label, _load_jsonl

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "data" / "fixtures" / "guided_b2_v1"
FIRST_ID = "G9"


def has_batch2(conn, tenant_id: str) -> bool:
    return conn.execute("SELECT 1 FROM case_labels WHERE tenant_id = %s AND label = %s AND label_key = %s LIMIT 1",
                        (tenant_id, LABEL_GUIDED, FIRST_ID)).fetchone() is not None


def seed_batch2(conn, *, tenant_id: str, now: datetime | None = None, cfg=None,
                fixture_dir: Path = FIXTURE_DIR) -> dict:
    """Process G9-G12 into `tenant_id` through the real pipeline. Returns {gid: case_id} ({} if present)."""
    from disputes.agents.llm import make_client
    from disputes.config import settings
    from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
    from disputes.intake.clock import zone
    from disputes.workflow.effective_config import effective_config
    from disputes.workflow.pipeline import default_deps, process_dispute

    cfg = cfg or effective_config(conn)
    if cfg.mode != "synthetic":
        raise RuntimeError("guided batch 2 pack refused: mode is not synthetic")
    with conn.transaction():
        if has_batch2(conn, tenant_id):
            return {}
    now = now or datetime.now(zone())
    today = now.astimezone(zone()).date()
    deps = default_deps(MockSystemOfRecord(fixture_dir / "sor_accounts.jsonl"),
                        make_client(settings().llm_backend, cfg), cfg)
    out: dict[str, str] = {}
    for env in _load_jsonl(fixture_dir / "acdvs.jsonl"):
        meta = env["fixture_meta"]
        received = today - timedelta(days=meta["days_earlier"])
        as_of = now if not meta["days_earlier"] else datetime.combine(received, time(10, 0), tzinfo=zone())
        res = process_dispute(conn, tenant_id=tenant_id, dispute=acdv_to_dispute(_dated(env, received), tenant_id=tenant_id),
                              deps=deps, cfg=cfg, now=as_of)
        if res.case_id is None:
            raise RuntimeError(f"guided {meta['guided_id']} was treated as a duplicate")
        with conn.transaction():
            _label(conn, tenant_id=tenant_id, case_id=res.case_id, gid=meta["guided_id"], title=meta["title"],
                   description=meta["description"])
        out[meta["guided_id"]] = res.case_id
    return out


__all__ = ["seed_batch2", "has_batch2", "FIXTURE_DIR", "SEED_ACTOR"]
