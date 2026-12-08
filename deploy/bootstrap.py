"""One-shot demo bootstrap (SYNTHETIC DATA ONLY). OWNER: deploy.

    python deploy/bootstrap.py          (in the image: python /app/deploy/bootstrap.py)

Idempotent; safe to run on every `docker compose up`:
  1. waits for Postgres (up to DISPUTES_BOOTSTRAP_WAIT_S, default 60 s);
  2. applies migrations (`disputes.cli migrate`);
  3. creates the synthetic tenants and demo users (`disputes.cli seed-demo`; existing users are
     left untouched, so their password does not change on re-runs);
  4. puts the R-49 guided demo cases G1-G8 into the demo tenant through the real pipeline, once
     (set DISPUTES_DEMO_GUIDED=0 to skip);
  5. imports the stored Stage 4 eval runs in data/quality/ for the R-59 quality scorecard;
  6. enqueues the committed synthetic fixture disputes for a tenant ONLY if that tenant has no jobs
     yet (set DISPUTES_DEMO_INGEST=0 to skip). The worker then processes them.

Prints which logins exist. The shared demo password is printed only when DISPUTES_ENV=dev (local
laptop), never in a hosted environment, and TOTP secrets are never printed (in local dev the MFA page
shows the current code when DISPUTES_DEV_SHOW_TOTP=1).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

SRC = Path(os.environ.get("DISPUTES_SRC_DIR") or Path(__file__).resolve().parents[1] / "src")
if (SRC / "disputes").is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import psycopg  # noqa: E402

from disputes import cli  # noqa: E402
from disputes.config import settings  # noqa: E402
from disputes.hosting import UnsafeHostedConfig, enforce_hosted_safety  # noqa: E402

FIXTURES = SRC / "data" / "fixtures"
# tenant -> committed synthetic fixture set
DEMO_INGEST = (("synthetic-tenant-0", "v1_seed20261107_n200"),
               ("synthetic-tenant-1", "seed20261019_n200"))


def wait_for_db(url: str, timeout_s: float) -> None:
    admin = cli._with_db(url, "postgres")
    deadline, last = time.monotonic() + timeout_s, None
    while time.monotonic() < deadline:
        try:
            psycopg.connect(admin, connect_timeout=3).close()
            return
        except psycopg.OperationalError as e:
            last = type(e).__name__
            time.sleep(1)
    raise SystemExit(f"bootstrap: database not reachable after {timeout_s:.0f}s ({last})")


def run(url: str, *, password: str | None, ingest: bool, env_name: str, guided: bool = True) -> dict:
    from disputes.db.core import connect, migrate
    created = cli._create_database(url)
    with connect(url) as c:
        applied = migrate(c)
        c.commit()
    out: dict = {"database_created": created, "migrations_applied": applied}
    with connect(url) as c:
        seeded = cli.seed_demo(c, password=password)
        users = c.execute("SELECT user_id, email, role, tenant_id FROM users ORDER BY role, user_id").fetchall()
    out["users_created_now"] = [u["user_id"] for u in seeded.get("users", [])]
    out["logins"] = [{"email": u["email"], "role": u["role"], "client": u["tenant_id"]} for u in users]
    if env_name == "dev":
        out["password"] = (seeded.get("password") if seeded.get("users")
                           else password or "(unchanged since first run; see the runbook to reset)")
    out["guided"] = {}
    if guided:
        from disputes.demo.guided import seed_guided
        with connect(url) as c:
            out["guided"] = seed_guided(c, tenant_id=cli.DEMO_GUIDED_TENANT)
        from disputes.demo.batch2 import seed_batch2     # batch 2: status, balance, three-category (G9-G12)
        with connect(url) as c:
            out["guided"].update(seed_batch2(c, tenant_id=cli.DEMO_GUIDED_TENANT))
    # R-59: stored Stage 4 runs for the quality scorecard (idempotent; synthetic eval results only)
    quality_dir = SRC / "data" / "quality"
    if quality_dir.is_dir():
        from disputes import quality
        with connect(url) as c:
            out["quality_runs"] = quality.import_dir(c, quality_dir)
    # R-50: "try your own letter" stays off unless the local config asks for it (DISPUTES_DEMO_LETTERS=1)
    if os.environ.get("DISPUTES_DEMO_LETTERS") == "1":
        from disputes.demo import letter
        with connect(url) as c:
            st_ = letter.tenant_state(c, cli.DEMO_GUIDED_TENANT)
            if st_ and st_["is_sandbox"] and not st_["letter_tool_enabled"]:
                letter.set_enabled(c, tenant_id=cli.DEMO_GUIDED_TENANT, on=True, actor_id="system:bootstrap",
                                   actor_role=None)
        out["letter_tool"] = "on"
    out["ingested"] = []
    from datetime import datetime
    from disputes.intake.clock import zone
    today = datetime.now(zone()).date()
    if ingest:
        with connect(url) as c:
            for tenant_id, fixture in DEMO_INGEST:
                has = c.execute("SELECT 1 FROM jobs WHERE tenant_id = %s LIMIT 1", (tenant_id,)).fetchone()
                if has:
                    continue
                # Dates moved so the set ends today: a fresh demo is not mostly past its due dates.
                r = cli.ingest(c, tenant_id=tenant_id, fixtures_dir=FIXTURES / fixture, fixture_dates=True,
                               relative_to=today)
                out["ingested"].append({"tenant_id": tenant_id, "fixture": fixture, "enqueued": r["enqueued"]})
    return out


def main() -> int:
    try:
        enforce_hosted_safety()
    except UnsafeHostedConfig as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    st = settings()
    wait_for_db(st.database_url, float(os.environ.get("DISPUTES_BOOTSTRAP_WAIT_S", "60")))
    out = run(st.database_url, password=os.environ.get("DISPUTES_DEMO_PASSWORD") or None,
              ingest=os.environ.get("DISPUTES_DEMO_INGEST", "1") != "0", env_name=st.environment,
              guided=os.environ.get("DISPUTES_DEMO_GUIDED", "1") != "0")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
