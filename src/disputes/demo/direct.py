"""R-63 demo pack: one DIRECT case (D1) and one cross-channel duplicate pair (D2: ACDV, then DIRECT). ALL SYNTHETIC.

Same two halves as `demo.batch2`:
1. `synthgen.direct.build_demo_fixture()` builds the pack deterministically (seed 20261211); it is committed under
   ``data/fixtures/direct_v1`` because the platform must never import `synthgen` (the deployed image has none).
   `tests/test_r63_direct.py` checks the committed files equal a fresh build.
2. `seed_direct(conn, tenant_id=..., now=...)` puts the pack through the real pipeline with a "Guided" label per
   case. Dates are relative to today (`days_earlier`). Idempotent: a tenant with the D1 label is left alone.
"""
from __future__ import annotations

import copy
from datetime import datetime, time, timedelta
from pathlib import Path

from disputes.demo.guided import LABEL_GUIDED, _label, _load_jsonl

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "data" / "fixtures" / "direct_v1"
ACCOUNT_PREFIX = "SYNACCT8"      # never a background, G1-G8 (SYNACCT…) or G9-G12 (SYNACCT9) account
FIRST_ID = "D1"
ACDV_DUE_BUSINESS_DAYS = 20


def has_direct(conn, tenant_id: str) -> bool:
    return conn.execute("SELECT 1 FROM case_labels WHERE tenant_id = %s AND label = %s AND label_key = %s LIMIT 1",
                        (tenant_id, LABEL_GUIDED, FIRST_ID)).fetchone() is not None


def _dated(env: dict, received) -> dict:
    from disputes.intake.clock import add_business_days
    e = copy.deepcopy(env)
    if "direct" in e:
        e["direct"]["date_received"] = received.isoformat()
    else:
        e["acdv"]["date_received"] = received.isoformat()
        e["acdv"]["response_due_date"] = add_business_days(received, ACDV_DUE_BUSINESS_DAYS).isoformat()
    return e


def seed_direct(conn, *, tenant_id: str, now: datetime | None = None, cfg=None, fixture_dir: Path = FIXTURE_DIR) -> dict:
    """Process the pack into `tenant_id` through the real pipeline. Returns {demo_id: case_id} ({} if present)."""
    from disputes.agents.llm import make_client
    from disputes.config import settings
    from disputes.contracts_bridge import MockSystemOfRecord, envelope_to_dispute
    from disputes.intake.clock import zone
    from disputes.workflow.effective_config import effective_config
    from disputes.workflow.pipeline import default_deps, process_dispute

    cfg = cfg or effective_config(conn)
    if cfg.mode != "synthetic":
        raise RuntimeError("direct demo pack refused: mode is not synthetic")
    with conn.transaction():
        if has_direct(conn, tenant_id):
            return {}
    now = now or datetime.now(zone())
    today = now.astimezone(zone()).date()
    deps = default_deps(MockSystemOfRecord(fixture_dir / "sor_accounts.jsonl"),
                        make_client(settings().llm_backend, cfg), cfg)
    out: dict[str, str] = {}
    for env in _load_jsonl(fixture_dir / "envelopes.jsonl"):
        meta = env["fixture_meta"]
        received = today - timedelta(days=meta["days_earlier"])
        as_of = now if not meta["days_earlier"] else datetime.combine(received, time(10, 0), tzinfo=zone())
        res = process_dispute(conn, tenant_id=tenant_id,
                              dispute=envelope_to_dispute(_dated(env, received), tenant_id=tenant_id),
                              deps=deps, cfg=cfg, now=as_of)
        if res.case_id is None:
            raise RuntimeError(f"direct demo {meta['demo_id']} was treated as a duplicate")
        with conn.transaction():
            _label(conn, tenant_id=tenant_id, case_id=res.case_id, gid=meta["demo_id"], title=meta["title"],
                   description=meta["description"])
        out[meta["demo_id"]] = res.case_id
    return out


__all__ = ["seed_direct", "has_direct", "FIXTURE_DIR", "ACCOUNT_PREFIX"]
