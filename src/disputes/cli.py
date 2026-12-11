"""Operator CLI. OWNER: platform-core.  Usage: `python -m disputes.cli <command> [options]`

    migrate                      create the database if missing, apply migrations
    seed-demo                    synthetic tenants, demo users (needs disputes.web.auth), staff access
    ingest --tenant T --fixtures DIR [--fixture-dates]
                                 enqueue one process_dispute job per line of DIR/acdvs.jsonl; the
                                 tenant's system of record is DIR/sor_accounts.jsonl
    work [--no-wait] [--max-jobs N] [--loop [--poll-interval S] [--clock-refresh-s S]]
                                 run the worker until the queue is empty; with --loop, keep polling
                                 every S seconds (default 5) until SIGTERM/SIGINT (container worker)
                                 and refresh R-05 clock states every --clock-refresh-s (default 300)
    serve [--host H] [--port P]  run the web app under uvicorn with proxy headers trusted only from
                                 DISPUTES_FORWARDED_ALLOW_IPS (default 127.0.0.1; set the VPC CIDR
                                 behind an ALB)
    refresh-clocks [--as-of ISO] one R-05 clock-refresh pass over open cases
    invite-admin --email E --name N
                                 bootstrap an ADMIN; prints a one-time invite path
    verify [--anchor-dir D] [--case CASE --tenant T]
                                 recompute the audit chains (exit 1 if broken)
    anchor [--anchor-dir D]      write a write-once anchor of the global head
    backup --out FILE            pg_dump -Fc of the database
    restore --file FILE --target-db NAME
                                 create NAME and pg_restore FILE into it
    letter-tool on|off [--tenant T]
                                 R-50: switch "try your own letter" for a sandbox tenant (audited)
    import-quality-run --t1 FILE [--t2 FILE] | --dir DIR | --started RUN_ID
                                 R-59: store a Stage 4 eval run for the quality scorecard (/ops/quality)

Settings come from `disputes.config.settings()` (DISPUTES_DATABASE_URL, DISPUTES_ANCHOR_DIR, ...);
`--database-url` overrides. Everything is SYNTHETIC. Every command first runs
`disputes.hosting.enforce_hosted_safety()` (refuses unsafe DISPUTES_ENV=demo settings; exit 2).
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql

from disputes.config import defaults, settings

DEMO_TENANTS = (("synthetic-tenant-0", "Example Fintech Lender (SYNTHETIC)"),
                ("synthetic-tenant-1", "Example Auto Finance (SYNTHETIC)"))
DEMO_GUIDED_TENANT = "synthetic-tenant-0"   # R-49 guided pack goes to the tenant shown to u-client-0
DEMO_STAFF = (("u-specialist-1", "SPECIALIST", "Demo Specialist One (SYNTHETIC)"),
              ("u-specialist-2", "SPECIALIST", "Demo Specialist Two (SYNTHETIC)"),
              ("u-supervisor-1", "SUPERVISOR", "Demo Supervisor One (SYNTHETIC)"),
              ("u-supervisor-2", "SUPERVISOR", "Demo Supervisor Two (SYNTHETIC)"),
              ("u-admin-1", "ADMIN", "Demo Admin (SYNTHETIC)"),
              ("u-auditor-1", "AUDITOR", "Demo Auditor (SYNTHETIC)"))
PG_BIN_DEFAULT = "/usr/lib/postgresql/16/bin"


def _pg_bin(name: str) -> str:
    d = os.environ.get("PGBIN", PG_BIN_DEFAULT)
    p = Path(d) / name
    return str(p) if p.exists() else (shutil.which(name) or name)


def _dbname(url: str) -> str:
    return urlsplit(url).path.lstrip("/")


def _with_db(url: str, dbname: str) -> str:
    u = urlsplit(url)
    return urlunsplit((u.scheme, u.netloc, "/" + dbname, u.query, u.fragment))


def _create_database(url: str, *, if_missing: bool = True) -> bool:
    name = _dbname(url)
    with psycopg.connect(_with_db(url, "postgres"), autocommit=True) as a:
        exists = a.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if exists:
            if if_missing:
                return False
            raise SystemExit(f"database {name} already exists; refusing to restore over it")
        a.execute(sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0").format(
            sql.Identifier(name)))
        return True


# ------------------------------------------------------------------------ commands
def cmd_migrate(url: str, args) -> int:
    from disputes.db.core import connect, migrate
    created = _create_database(url)
    with connect(url) as c:
        applied = migrate(c)
        c.commit()
    print(json.dumps({"database_created": created, "applied": applied}))
    return 0


def _web_auth():
    try:
        from disputes.web.auth import hash_password, new_totp_secret
        return hash_password, new_totp_secret
    except (ImportError, AttributeError):
        return None


def seed_demo(conn, *, password: str | None = None) -> dict:
    """Tenants always; users + staff access only if disputes.web.auth provides hashing/TOTP."""
    from disputes.audit.chain import append_event
    from disputes.db.core import ensure_tenant
    from disputes.domain import ActorType
    out: dict = {"tenants": [t for t, _ in DEMO_TENANTS], "users": [], "skipped_users": None}
    with conn.transaction():
        for tid, name in DEMO_TENANTS:
            ensure_tenant(conn, tid, name, synthetic=True)
        # R-48 (local part): the demo tenant shown to u-client-0 is a sandbox, so R-50's gate is the hosted rule.
        conn.execute("UPDATE tenants SET is_sandbox = true WHERE tenant_id = %s", (DEMO_GUIDED_TENANT,))
    auth = _web_auth()
    if auth is None:
        out["skipped_users"] = ("disputes.web.auth.hash_password / new_totp_secret not available yet "
                                "(web module); tenants seeded, users skipped")
        return out
    hash_password, new_totp_secret = auth
    password = password or os.environ.get("DISPUTES_DEMO_PASSWORD") or secrets.token_urlsafe(12)
    users = [(uid, role, name, None) for uid, role, name in DEMO_STAFF]
    users += [(f"u-client-{i}", "CLIENT_VIEWER", f"Demo Client Viewer {i} (SYNTHETIC)", tid)
              for i, (tid, _) in enumerate(DEMO_TENANTS)]
    with conn.transaction():
        for uid, role, name, tid in users:
            totp = new_totp_secret()
            row = conn.execute(
                "INSERT INTO users (user_id, email, display_name, role, tenant_id, password_hash, totp_secret) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (user_id) DO NOTHING RETURNING user_id",
                (uid, f"{uid}@demo.invalid", name, role, tid, hash_password(password), totp)).fetchone()
            if row is None:
                continue
            out["users"].append({"user_id": uid, "email": f"{uid}@demo.invalid", "role": role, "tenant_id": tid,
                                 "totp_secret": totp})
            append_event(conn, tenant_id=tid or "ops", case_id=None, event_type="USER_CREATED",
                         actor_type=ActorType.SYSTEM, actor_id="system:seed-demo", actor_role=None,
                         payload={"user_id": uid, "role": role, "tenant_id": tid, "synthetic": True})
        for uid, role, _, _ in users:
            if role == "CLIENT_VIEWER":
                continue
            for tid, _ in DEMO_TENANTS:
                conn.execute("INSERT INTO staff_tenant_access (user_id, tenant_id) VALUES (%s,%s) "
                             "ON CONFLICT DO NOTHING", (uid, tid))
    out["password"] = password if out["users"] else None
    return out


def cmd_seed_demo(url: str, args) -> int:
    from disputes.db.core import connect
    with connect(url) as c:
        out = seed_demo(c, password=args.password)
    if out.get("skipped_users"):
        print("NOTE: " + out["skipped_users"], file=sys.stderr)
    print(json.dumps(out, indent=2))
    return 0


def _relative_dates(env: dict, *, latest: date, today: date, compress: float) -> dict:
    """Demo: move a fixture's dates so the set ends today. Each case's intake date moves to
    today - round((latest - intake) * compress) days (order and same-day pairs preserved, so repeats and
    duplicates still link), and its received and due dates keep their offsets from intake. Unparseable
    dates (malformed scenarios) are left as they are."""
    meta = env.get("fixture_meta") or {}
    try:
        ing = date.fromisoformat(meta["ingest_date"])
    except (KeyError, TypeError, ValueError):
        return env
    new_ing = today - timedelta(days=round((latest - ing).days * compress))
    env = json.loads(json.dumps(env))
    a = env.get("acdv") or {}
    for k in ("date_received", "response_due_date"):
        try:
            a[k] = (new_ing + (date.fromisoformat(a[k]) - ing)).isoformat()
        except (KeyError, TypeError, ValueError):
            pass
    env["fixture_meta"] = {**meta, "ingest_date": new_ing.isoformat(), "original_ingest_date": ing.isoformat()}
    return env


def ingest(conn, *, tenant_id: str, fixtures_dir, fixture_dates: bool = False, relative_to: date | None = None,
           compress: float = 0.2) -> dict:
    """Enqueue a fixture set. `fixture_dates` replays each case at its fixture intake date. `relative_to`
    (demo) first moves every date so the set ends on that day (see _relative_dates) and implies
    fixture_dates, so a fresh demo is not mostly past its due dates."""
    from disputes.workflow import jobs
    d = Path(fixtures_dir).resolve()
    acdvs, sor = d / "acdvs.jsonl", d / "sor_accounts.jsonl"
    if not acdvs.exists() or not sor.exists():
        raise SystemExit(f"{d} must contain acdvs.jsonl and sor_accounts.jsonl")
    with conn.transaction():
        if conn.execute("SELECT 1 FROM tenants WHERE tenant_id = %s", (tenant_id,)).fetchone() is None:
            raise SystemExit(f"unknown tenant {tenant_id}; run seed-demo first")
    n = 0
    lines = [ln for ln in acdvs.read_text(encoding="utf-8").splitlines() if ln.strip()]
    latest = None
    if relative_to is not None:
        fixture_dates = True
        dates = []
        for ln in lines:
            try:
                dates.append(date.fromisoformat(json.loads(ln)["fixture_meta"]["ingest_date"]))
            except (KeyError, TypeError, ValueError):
                pass
        latest = max(dates) if dates else None
    for line in lines:
        env = json.loads(line)
        if latest is not None:
            env = _relative_dates(env, latest=latest, today=relative_to, compress=compress)
        payload = {"envelope": env, "sor_path": str(sor)}
        meta = env.get("fixture_meta") or {}
        if fixture_dates and meta.get("ingest_date"):
            payload["as_of"] = f"{meta['ingest_date']}T15:00:00+00:00"
            if relative_to is not None and meta["ingest_date"] == relative_to.isoformat():
                payload["as_of"] = datetime.now(timezone.utc).isoformat()   # never in the future
        jobs.enqueue(conn, tenant_id=tenant_id, kind="process_dispute", payload=payload)
        n += 1
    return {"tenant_id": tenant_id, "enqueued": n, "sor": str(sor)}


def cmd_seed_guided(url: str, args) -> int:
    from disputes.db.core import connect
    from disputes.demo.batch2 import seed_batch2
    from disputes.demo.guided import seed_guided
    with connect(url) as c:
        out = seed_guided(c, tenant_id=args.tenant)
    with connect(url) as c:     # batch 2 guided cases G9-G12 (idempotent on their own)
        out.update(seed_batch2(c, tenant_id=args.tenant))
    from disputes.demo.direct import seed_direct
    with connect(url) as c:     # R-63 direct case D1 and cross-channel pair D2 (idempotent on their own)
        out.update(seed_direct(c, tenant_id=args.tenant))
    print(json.dumps({"tenant_id": args.tenant, "guided": out,
                      "note": None if out else "guided pack already present; nothing done"}))
    return 0


def cmd_ingest(url: str, args) -> int:
    from disputes.db.core import connect
    with connect(url) as c:
        rel = None
        if args.relative_to_today:
            from disputes.intake.clock import zone
            rel = datetime.now(zone()).date()
        print(json.dumps(ingest(c, tenant_id=args.tenant, fixtures_dir=args.fixtures,
                                fixture_dates=args.fixture_dates, relative_to=rel)))
    return 0


def cmd_work(url: str, args) -> int:
    from disputes.db.core import connect
    from disputes.workflow.effective_config import effective_config
    from disputes.workflow.worker import run_worker
    try:
        from disputes.rules.gate import check_tables
        check_tables(defaults())
    except NotImplementedError:
        print("WARNING: rules.gate.check_tables not implemented yet; R-35 gate skipped", file=sys.stderr)
    if args.loop:
        return work_loop(url, poll_interval_s=args.poll_interval,
                         clock_refresh_s=args.clock_refresh_s if args.clock_refresh_s is not None else 300.0)
    with connect(url) as c:
        stats = run_worker(c, cfg=effective_config(c), cfg_loader=effective_config, max_jobs=args.max_jobs,
                           wait_for_backoff=not args.no_wait, clock_refresh_s=args.clock_refresh_s)
    print(json.dumps(stats))
    return 0


def work_loop(url: str, *, cfg=None, poll_interval_s: float = 5.0, stop=None, max_idle_polls: int | None = None,
              reconnect_max_s: float = 60.0, clock_refresh_s: float | None = 300.0) -> int:
    """Long-running worker (deploy): drain the queue, sleep `poll_interval_s` when it is empty, repeat.
    Stops cleanly on SIGTERM/SIGINT (ECS sends SIGTERM) between jobs. A lost database connection is
    retried with capped backoff instead of crashing. `stop` (threading.Event) and `max_idle_polls`
    exist for tests. Hardening: without `cfg`, the shared effective config (config_versions) is
    re-read before every job; the R-05 clock refresh runs every `clock_refresh_s` seconds."""
    import logging
    import signal
    import threading
    import time as _time
    from disputes.db.core import connect
    from disputes.workflow.effective_config import effective_config
    from disputes.workflow.worker import clock_pass, run_worker
    last_refresh = None
    log = logging.getLogger("disputes.worker")
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
    idle, backoff = 0, 1.0
    print(json.dumps({"worker": "started", "poll_interval_s": poll_interval_s}), flush=True)
    while not stop.is_set():
        try:
            with connect(url) as c:
                backoff = 1.0
                while not stop.is_set():
                    if clock_refresh_s and (last_refresh is None or _time.monotonic() - last_refresh >= clock_refresh_s):
                        clock_pass(c, cfg or effective_config(c))
                        last_refresh = _time.monotonic()
                    stats = run_worker(c, cfg=cfg or effective_config(c), cfg_loader=None if cfg else effective_config,
                                       max_jobs=50, wait_for_backoff=False)
                    worked = sum(stats[k] for k in ("done", "retry", "dead", "lost", "reaped"))
                    if worked:
                        idle = 0
                        print(json.dumps({k: stats[k] for k in ("done", "retry", "dead", "lost", "reaped")}),
                              flush=True)
                        continue
                    idle += 1
                    if max_idle_polls is not None and idle >= max_idle_polls:
                        stop.set()
                        break
                    stop.wait(poll_interval_s)
        except psycopg.OperationalError as e:
            log.warning("worker: database unavailable (%s); retrying in %.0fs", type(e).__name__, backoff)
            stop.wait(backoff)
            backoff = min(backoff * 2, reconnect_max_s)
    print(json.dumps({"worker": "stopped"}), flush=True)
    return 0


def cmd_serve(url: str, args) -> int:
    import logging
    import uvicorn
    from disputes.web.app import create_app
    from disputes.web.pii import install_log_masking
    logging.basicConfig(level=logging.INFO)
    install_log_masking()
    uvicorn.run(create_app(database_url=url), host=args.host, port=args.port, log_config=None,
                proxy_headers=True,
                forwarded_allow_ips=os.environ.get("DISPUTES_FORWARDED_ALLOW_IPS", "127.0.0.1"),
                server_header=False, timeout_graceful_shutdown=20,
                access_log=False)  # hardening: disputes.web.request logs requests (masked, invite tokens redacted)
    return 0


def cmd_refresh_clocks(url: str, args) -> int:
    """R-05: one clock-refresh pass over open cases (hardening). Safe to run from a scheduler."""
    from datetime import datetime, timezone
    from disputes.db.core import connect
    from disputes.workflow.clock_refresh import refresh_clocks
    from disputes.workflow.effective_config import effective_config
    now = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    with connect(url) as c:
        print(json.dumps(refresh_clocks(c, cfg=effective_config(c), now=now)))
    return 0


def cmd_invite_admin(url: str, args) -> int:
    """Bootstrap (hardening): create an ADMIN with a one-time invite link (password + TOTP are set by
    the person who opens it). Prints the path once; only its hash is stored."""
    from disputes.db.core import connect
    from disputes.web.admin_users import AdminError, create_user
    with connect(url) as c:
        try:
            out = create_user(c, actor_id="system:cli", actor_role=None, email=args.email,
                              display_name=args.name, role="ADMIN", client_tenant=None, staff_tenants=[])
        except AdminError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        c.commit()
    print(json.dumps({"user_id": out["user_id"], "invite_path": out["invite_path"],
                      "note": "open <base-url><invite_path> within 72 hours; shown once"}))
    return 0


def cmd_verify(url: str, args) -> int:
    from disputes.audit.verify import verify_all, verify_case
    from disputes.db.core import connect
    with connect(url) as c:
        if args.case:
            if not args.tenant:
                raise SystemExit("--case needs --tenant")
            res = verify_case(c, tenant_id=args.tenant, case_id=args.case)
        else:
            res = verify_all(c, anchor_dir=args.anchor_dir or settings().anchor_dir)
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


def cmd_anchor(url: str, args) -> int:
    from disputes.audit.anchor import write_anchor
    from disputes.db.core import connect
    with connect(url) as c:
        print(json.dumps(write_anchor(c, args.anchor_dir or settings().anchor_dir)))
    return 0


def backup(url: str, out_file) -> dict:
    out = Path(out_file)
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([_pg_bin("pg_dump"), "--format=custom", "--no-owner", f"--file={out}", f"--dbname={url}"],
                   check=True, capture_output=True, text=True)
    return {"file": str(out), "bytes": out.stat().st_size}


def restore(url: str, in_file, target_db: str) -> dict:
    target = _with_db(url, target_db)
    _create_database(target, if_missing=False)
    subprocess.run([_pg_bin("pg_restore"), "--no-owner", "--exit-on-error", f"--dbname={target}", str(in_file)],
                   check=True, capture_output=True, text=True)
    return {"restored_to": target_db}


def cmd_backup(url: str, args) -> int:
    print(json.dumps(backup(url, args.out)))
    return 0


def cmd_restore(url: str, args) -> int:
    print(json.dumps(restore(url, args.file, args.target_db)))
    return 0


def cmd_check_cycle(url: str, args) -> int:
    """R-57: compare open corrections with a next-cycle file (or queue it for the worker with --enqueue)."""
    from disputes.cycle import KIND, check_cycle
    from disputes.db.core import connect
    with connect(url) as c:
        if args.enqueue:
            from disputes.workflow import jobs
            print(json.dumps({"job_id": jobs.enqueue(c, tenant_id=args.tenant, kind=KIND,
                                                      payload={"path": str(Path(args.file).resolve())})}))
            return 0
        print(json.dumps(check_cycle(c, tenant_id=args.tenant, path=Path(args.file), actor_id="system:cli"),
                         sort_keys=True))
    return 0


def cmd_quality_run(url: str, args) -> int:
    """R-59: store a Stage 4 run for the quality scorecard (or mark one as started)."""
    from disputes import quality
    from disputes.db.core import connect
    with connect(url) as c:
        if args.started:
            quality.mark_started(c, run_id=args.started)
            c.commit()
            print(json.dumps({"run_id": args.started, "status": "RUNNING"}))
            return 0
        if args.dir:
            print(json.dumps(quality.import_dir(c, Path(args.dir), actor_id="system:cli")))
            return 0
        if not args.t1:
            print("ERROR: give --t1 FILE [--t2 FILE], --dir DIR or --started RUN_ID", file=sys.stderr)
            return 2
        try:
            print(json.dumps(quality.import_run(c, t1_path=Path(args.t1), t2_path=Path(args.t2) if args.t2 else None,
                                                holdout_path=Path(args.holdout) if args.holdout else None)))
        except quality.QualityImportError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
    return 0


def cmd_letter_tool(url: str, args) -> int:
    """R-50: switch "try your own letter" on or off for a sandbox tenant (audited, local config)."""
    from disputes.db.core import connect
    from disputes.demo import letter
    with connect(url) as c:
        try:
            letter.set_enabled(c, tenant_id=args.tenant, on=args.state == "on", actor_id="system:cli", actor_role=None)
        except letter.LetterRefused as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
    print(json.dumps({"tenant_id": args.tenant, "letter_tool_enabled": args.state == "on"}))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="disputes.cli", description="Disputes platform operator CLI (SYNTHETIC)")
    p.add_argument("--database-url", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    s = sub.add_parser("seed-demo")
    s.add_argument("--password", default=None)
    s = sub.add_parser("seed-guided", help="R-49: put the guided demo cases G1-G8 into a tenant (idempotent)")
    s.add_argument("--tenant", default=DEMO_GUIDED_TENANT)
    s = sub.add_parser("ingest")
    s.add_argument("--tenant", required=True)
    s.add_argument("--fixtures", required=True)
    s.add_argument("--fixture-dates", action="store_true",
                   help="use each fixture's ingest_date as the pipeline clock (replay)")
    s.add_argument("--relative-to-today", action="store_true",
                   help="demo: move the set's dates so it ends today (implies --fixture-dates)")
    s = sub.add_parser("work")
    s.add_argument("--max-jobs", type=int, default=None)
    s.add_argument("--no-wait", action="store_true", help="do not wait for jobs in backoff")
    s.add_argument("--loop", action="store_true", help="keep running and poll for new jobs (container worker)")
    s.add_argument("--poll-interval", type=float, default=5.0, help="seconds between polls when idle (--loop)")
    s.add_argument("--clock-refresh-s", type=float, default=None,
                   help="R-05 clock refresh interval (default 300 with --loop; off for a one-shot drain)")
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s = sub.add_parser("refresh-clocks")
    s.add_argument("--as-of", default=None, help="ISO datetime to evaluate at (default now)")
    s = sub.add_parser("invite-admin")
    s.add_argument("--email", required=True)
    s.add_argument("--name", required=True)
    s = sub.add_parser("verify")
    s.add_argument("--anchor-dir", default=None)
    s.add_argument("--case", default=None)
    s.add_argument("--tenant", default=None)
    s = sub.add_parser("anchor")
    s.add_argument("--anchor-dir", default=None)
    s = sub.add_parser("backup")
    s.add_argument("--out", required=True)
    s = sub.add_parser("restore")
    s.add_argument("--file", required=True)
    s.add_argument("--target-db", required=True)
    s = sub.add_parser("check-cycle", help="R-57: next-cycle consistency check")
    s.add_argument("--tenant", required=True)
    s.add_argument("--file", required=True)
    s.add_argument("--enqueue", action="store_true", help="queue a worker job instead of running now")
    s = sub.add_parser("import-quality-run", help="R-59: store a Stage 4 eval run for /ops/quality")
    s.add_argument("--t1", default=None, help="T1 result file from `python -m evals run --tier t1 --save`")
    s.add_argument("--t2", default=None, help="T2 result file of the same code version (B5)")
    s.add_argument("--holdout", default=None, help="external fraud holdout result of the same code version")
    s.add_argument("--dir", default=None, help="import every t1-*.json (with its t2 twin) in a directory")
    s.add_argument("--started", default=None, metavar="RUN_ID", help="only record that a run has started")
    s = sub.add_parser("letter-tool", help="R-50: switch try-your-own-letter on/off for a sandbox tenant")
    s.add_argument("state", choices=["on", "off"])
    s.add_argument("--tenant", default=DEMO_GUIDED_TENANT)
    args = p.parse_args(argv)
    from disputes.hosting import UnsafeHostedConfig, enforce_hosted_safety
    try:
        enforce_hosted_safety()
    except UnsafeHostedConfig as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    url = args.database_url or settings().database_url
    handlers = {"migrate": cmd_migrate, "seed-demo": cmd_seed_demo, "seed-guided": cmd_seed_guided, "ingest": cmd_ingest, "work": cmd_work,
                "verify": cmd_verify, "anchor": cmd_anchor, "backup": cmd_backup, "restore": cmd_restore,
                "serve": cmd_serve, "refresh-clocks": cmd_refresh_clocks, "invite-admin": cmd_invite_admin,
                "check-cycle": cmd_check_cycle, "import-quality-run": cmd_quality_run,
                "letter-tool": cmd_letter_tool}
    return handlers[args.cmd](url, args)


if __name__ == "__main__":
    sys.exit(main())
