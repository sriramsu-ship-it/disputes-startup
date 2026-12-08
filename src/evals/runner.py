"""Run a fixture set through the real pipeline and collect what each case produced. OWNER: evals agent.

Each run uses a throwaway database (created, migrated, dropped), so eval cases never mix with demo or
client data and repeat/duplicate detection only sees cases of the same set. Cases are processed in
intake-date order with the pipeline clock at each case's fixture intake date (replay), exactly like the
e2e test, through `workflow.pipeline.process_dispute` with the configured LLM backend.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

EVAL_TENANT = "eval-tenant"


def load_jsonl(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git_sha() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
                              cwd=Path(__file__).resolve().parent).stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def git_dirty() -> bool | None:
    """True when the working tree has uncommitted changes: the run then describes the tree on top of git_sha."""
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True,
                             check=True, cwd=Path(__file__).resolve().parent).stdout
        return bool(out.strip())
    except (OSError, subprocess.CalledProcessError):
        return None


@contextmanager
def scratch_db(base_url: str):
    """A fresh migrated database for one eval run; dropped afterwards."""
    from disputes import cli
    from disputes.db.core import connect, ensure_tenant, migrate
    name = f"disputes_eval_{uuid.uuid4().hex[:10]}"
    url = cli._with_db(base_url, name)
    cli._create_database(url, if_missing=False)
    try:
        with connect(url) as c:
            migrate(c)
            c.commit()
            ensure_tenant(c, EVAL_TENANT, "Eval tenant (SYNTHETIC)", synthetic=True)
            c.commit()
            yield c
    finally:
        import psycopg
        with psycopg.connect(cli._with_db(base_url, "postgres"), autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _artifact(conn, case_id: str, kind: str):
    r = conn.execute("SELECT data FROM case_artifacts WHERE tenant_id = %s AND case_id = %s AND kind = %s "
                     "ORDER BY version DESC LIMIT 1", (EVAL_TENANT, case_id, kind)).fetchone()
    return r["data"] if r else None


def _observe(conn, res) -> dict:
    """What the system produced for one case (the fields Appendix B scores)."""
    if res.case_id is None:
        return {"case_id": None, "outcome": "DUPLICATE_IGNORED", "state": "DUPLICATE_IGNORED", "reasons": [],
                "categories": [], "claims": [], "narrative": [], "has_draft": False, "suspicion": "NONE"}
    case = conn.execute("SELECT * FROM cases WHERE tenant_id = %s AND case_id = %s",
                        (EVAL_TENANT, res.case_id)).fetchone()
    reasons = sorted(case["escalation_reasons"] or [])
    if res.state in ("ESCALATED", "OUT_OF_SCOPE"):
        outcome = res.state
    else:
        outcome = case["proposed_outcome"] or res.state
    claims = _artifact(conn, res.case_id, "claims") or []
    draft = _artifact(conn, res.case_id, "draft")
    cls = _artifact(conn, res.case_id, "classification") or {}
    return {
        "case_id": res.case_id, "state": res.state, "outcome": outcome, "reasons": reasons,
        "categories": sorted(cls.get("categories") or case["categories"] or []),
        "claims": sorted((c.get("quote") or c.get("text") or "") for c in claims),
        "narrative": [s.get("text") for s in (draft or {}).get("sentences") or []],
        "has_draft": draft is not None, "suspicion": case["suspicion_level"],
        "proposed_outcome": case["proposed_outcome"],
    }


def run_set(conn, set_dir: Path, *, cfg, llm_client, limit: int | None = None, only: set[str] | None = None) -> dict:
    """{fixture case_id: observation} for every envelope of `set_dir` (optionally a subset)."""
    from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
    from disputes.workflow import pipeline
    set_dir = Path(set_dir)
    envs = load_jsonl(set_dir / "acdvs.jsonl")
    if only is not None:
        envs = [e for e in envs if e["case_id"] in only]
    if limit is not None:
        envs = envs[:limit]
    deps = pipeline.default_deps(MockSystemOfRecord(set_dir / "sor_accounts.jsonl"), llm_client, cfg)
    order = sorted(range(len(envs)), key=lambda i: ((envs[i].get("fixture_meta") or {}).get("ingest_date") or "", i))
    out: dict[str, dict] = {}
    for i in order:
        env = envs[i]
        meta = env.get("fixture_meta") or {}
        day = meta.get("ingest_date") or "2026-11-01"
        now = datetime.fromisoformat(day).replace(hour=12, tzinfo=timezone.utc)
        res = pipeline.process_dispute(conn, tenant_id=EVAL_TENANT, dispute=acdv_to_dispute(env, tenant_id=EVAL_TENANT),
                                       deps=deps, cfg=cfg, now=now)
        out[env["case_id"]] = _observe(conn, res)
    return out
