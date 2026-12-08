"""R-57 next-cycle consistency check (docs/product/roadmap-2026-12.md §4). ALL SYNTHETIC.

Input: a synthetic next-cycle furnishing file (JSON lines; first line is the header
{synthetic: true, schema_version: placeholder-cycle-0.1, tenant_id, cycle, file_date}; then one row per
CRA and account: {cra, account_number, payment_history: {YYYY-MM: rating}, fields: {field: {YYYY-MM: value}}}).
A payment-rating change is looked up in `payment_history`; any other field (account status, dates, current
balance, amount past due; batch 2, AC-60.4) in `fields[field]`. Blank is "" in the file; a null on either
side is read as "" so a correction to a blank date compares equal to a blank in the file. The generator is
`python -m synthgen.cli next-cycle` (synthgen/nextcycle.py).

For each open CRA correction (GENERATED or MISMATCH_NEXT_CYCLE) whose effective cycle is on or before
the file's cycle:
- MODIFY: the row for (CRA, account) must carry every corrected value. A reverted value -> REVERTED;
  no row -> MISSING.
- DELETE: the account must be absent for that CRA; present -> REAPPEARED.
Match -> CONFIRMED_NEXT_CYCLE (and any open alert closes). Mismatch -> MISMATCH_NEXT_CYCLE and one open
re-reporting alert per correction. Accounts with no correction are never alerted (R-57 item 3).
Each case compared gets one CYCLE_CHECKED audit event carrying the file hash. Re-running the same file
(same tenant and hash) changes nothing but writes one CYCLE_RECHECKED event (AC-57.3). Deterministic.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

from disputes import corrections as co
from disputes.audit.chain import append_event
from disputes.domain import ActorType

SCHEMA = "placeholder-cycle-0.1"
KIND = "check_cycle"
SYSTEM = "system:next-cycle"


class CycleFileError(ValueError):
    pass


def read_file(path: Path) -> tuple[dict, dict, str]:
    """(header, {(cra, account): row}, sha256 of the bytes)."""
    raw = Path(path).read_bytes()
    lines = [json.loads(l) for l in raw.decode("utf-8").splitlines() if l.strip()]
    if not lines:
        raise CycleFileError("empty next-cycle file")
    head = lines[0]
    if head.get("synthetic") is not True or head.get("schema_version") != SCHEMA:
        raise CycleFileError("not a synthetic next-cycle file (schema placeholder-cycle-0.1)")
    for k in ("tenant_id", "cycle", "file_date"):
        if not head.get(k):
            raise CycleFileError(f"header is missing {k}")
    rows = {}
    for r in lines[1:]:
        rows[(r["cra"], r["account_number"])] = r
    return head, rows, hashlib.sha256(raw).hexdigest()


def compare(corr: dict, rows: dict, *, case: dict) -> dict | None:
    """None when the file carries the correction; else the first difference."""
    row = rows.get((corr["cra"], case["account_number"]))
    if corr["outcome"] == "DELETE":
        if row is None:
            return None
        return {"kind": "REAPPEARED", "field": "account", "month": None, "expected": "deleted", "found": "reported"}
    if row is None:
        c = (corr["changes"] or [{}])[0]
        return {"kind": "MISSING", "field": c.get("field") or "payment_rating", "month": c.get("month"),
                "expected": str(c.get("to")), "found": "not in file"}
    for c in corr["changes"]:
        field = c.get("field") or "payment_rating"
        if field == "payment_rating":
            src = row.get("payment_history") or {}
            want = c.get("to")
        else:
            src = (row.get("fields") or {}).get(field) or {}
            want = "" if c.get("to") is None else c.get("to")
        month = c.get("month")
        present = isinstance(src, dict) and month in src
        got = src.get(month) if present else None
        if field != "payment_rating" and present and got is None:
            got = ""
        if not present or got != want:
            return {"kind": "REVERTED" if present and got is not None else "MISSING", "field": field,
                    "month": month, "expected": str(want),
                    "found": str(got) if present and got is not None else "not in file"}
    return None


def check_cycle(conn, *, tenant_id: str, path: Path, actor_id: str = SYSTEM, actor_role: str | None = None) -> dict:
    head, rows, sha = read_file(path)
    if head["tenant_id"] != tenant_id:
        raise CycleFileError("the file is for another tenant")
    file_date = date.fromisoformat(head["file_date"])
    from disputes.web.views import local_today
    if file_date > local_today():   # UX review of #37: a next-cycle file cannot come from the future
        raise CycleFileError(f"the file is dated {file_date.isoformat()}, after today")
    with conn.transaction():
        prior = conn.execute("SELECT * FROM cycle_checks WHERE tenant_id = %s AND file_sha256 = %s FOR UPDATE",
                             (tenant_id, sha)).fetchone()
        if prior is not None:                                    # AC-57.3: idempotent
            conn.execute("UPDATE cycle_checks SET rechecks = rechecks + 1 WHERE check_id = %s", (prior["check_id"],))
            conn.execute("UPDATE reporting_alerts SET rechecked_at = now() WHERE tenant_id = %s AND file_sha256 = %s "
                         "AND closed_at IS NULL", (tenant_id, sha))
            append_event(conn, tenant_id=tenant_id, case_id=None, event_type="CYCLE_RECHECKED",
                         actor_type=ActorType.SYSTEM if actor_id.startswith("system") else ActorType.HUMAN,
                         actor_id=actor_id, actor_role=actor_role,
                         payload={"file_sha256": sha, "cycle": head["cycle"], "unchanged": True})
            return {**prior["summary"], "rechecked": True}
        corrs = conn.execute(
            "SELECT k.*, c.account_number FROM cra_corrections k JOIN cases c ON c.case_id = k.case_id "
            "AND c.tenant_id = k.tenant_id WHERE k.tenant_id = %s AND k.cra IS NOT NULL AND k.state = ANY(%s) "
            "AND k.effective_cycle <= %s ORDER BY k.case_id, k.correction_id",
            (tenant_id, list(co.OPEN_STATES), head["cycle"])).fetchall()
        by_case: dict[str, list] = {}
        for k in corrs:
            by_case.setdefault(k["case_id"], []).append(dict(k))
        summary = {"file_sha256": sha, "cycle": head["cycle"], "file_date": head["file_date"],
                   "compared": 0, "confirmed": 0, "mismatched": 0, "alerts_opened": 0, "alerts_closed": 0}
        for case_id, ks in by_case.items():
            results = []
            for k in ks:
                diff = compare(k, rows, case={"account_number": k["account_number"]})
                summary["compared"] += 1
                if diff is None:
                    co.set_state(conn, tenant_id=tenant_id, correction_id=k["correction_id"],
                                 state="CONFIRMED_NEXT_CYCLE", actor_type=ActorType.SYSTEM, actor_id=SYSTEM,
                                 detail={"file_sha256": sha})
                    summary["confirmed"] += 1
                    summary["alerts_closed"] += _close_alert(conn, tenant_id, k, file_date, sha)
                    results.append({"correction_id": k["correction_id"], "result": "MATCH"})
                else:
                    co.set_state(conn, tenant_id=tenant_id, correction_id=k["correction_id"],
                                 state="MISMATCH_NEXT_CYCLE", actor_type=ActorType.SYSTEM, actor_id=SYSTEM,
                                 detail={"file_sha256": sha, **diff})
                    summary["mismatched"] += 1
                    summary["alerts_opened"] += _open_alert(conn, tenant_id, k, diff, file_date, sha)
                    results.append({"correction_id": k["correction_id"], "result": "MISMATCH", **diff})
            _sor_follow(conn, tenant_id, case_id)
            append_event(conn, tenant_id=tenant_id, case_id=case_id, event_type="CYCLE_CHECKED",
                         actor_type=ActorType.SYSTEM, actor_id=SYSTEM, actor_role=None,
                         payload={"rule_id": "R-57", "file_sha256": sha, "cycle": head["cycle"],
                                  "file_date": head["file_date"], "results": results})
        _check_blocks(conn, tenant_id, rows, file_date, sha, summary)
        conn.execute("INSERT INTO cycle_checks (tenant_id, file_sha256, cycle, file_date, checked_by, summary) "
                     "VALUES (%s,%s,%s,%s,%s,%s::jsonb)",
                     (tenant_id, sha, head["cycle"], file_date, actor_id, json.dumps(summary, sort_keys=True)))
    return summary


def _check_blocks(conn, tenant_id, rows, file_date, sha, summary) -> None:
    """R-62 item 2a: blocked information furnished again to a blocked CRA raises a blocked-data alert; a later
    file without it closes the alert. Accounts with no active block are never alerted (AC-62.1)."""
    from disputes import blocks
    summary["blocked_alerts_opened"] = summary["blocked_alerts_closed"] = 0
    for b in blocks.listing(conn, tenant_id=tenant_id):
        for cra in b["cras"]:
            found = blocks.blocked_in_row(b, rows.get((cra, b["account_number"])))
            cur = conn.execute("SELECT alert_id FROM reporting_alerts WHERE block_id = %s AND cra = %s "
                               "AND closed_at IS NULL", (b["block_id"], cra)).fetchone()
            if found is None:
                if cur is not None:
                    conn.execute("UPDATE reporting_alerts SET closed_at = now(), closed_file_date = %s "
                                 "WHERE alert_id = %s", (file_date, cur["alert_id"]))
                    append_event(conn, tenant_id=tenant_id, case_id=b["case_id"], event_type="BLOCKED_DATA_ALERT_CLOSED",
                                 actor_type=ActorType.SYSTEM, actor_id=SYSTEM, actor_role=None,
                                 payload={"rule_id": "R-62", "alert_id": cur["alert_id"], "block_id": b["block_id"],
                                          "file_sha256": sha})
                    summary["blocked_alerts_closed"] += 1
                continue
            if cur is not None:
                conn.execute("UPDATE reporting_alerts SET found = %s, file_sha256 = %s, file_date = %s, "
                             "rechecked_at = now() WHERE alert_id = %s", (found, sha, file_date, cur["alert_id"]))
                continue
            a = conn.execute(
                "INSERT INTO reporting_alerts (tenant_id, case_id, block_id, cra, account_number, kind, field, month, "
                "expected, found, file_sha256, file_date) VALUES (%s,%s,%s,%s,%s,'BLOCKED_DATA',%s,%s,%s,%s,%s,%s) "
                "RETURNING alert_id",
                (tenant_id, b["case_id"], b["block_id"], cra, b["account_number"], b["scope"], b.get("ph_from"),
                 "not furnished (identity-theft block)", found, sha, file_date)).fetchone()
            append_event(conn, tenant_id=tenant_id, case_id=b["case_id"], event_type="BLOCKED_DATA_ALERT_OPENED",
                         actor_type=ActorType.SYSTEM, actor_id=SYSTEM, actor_role=None,
                         payload={"rule_id": "R-62", "alert_id": a["alert_id"], "block_id": b["block_id"], "cra": cra,
                                  "found": found, "file_sha256": sha})
            summary["blocked_alerts_opened"] += 1


def _open_alert(conn, tenant_id, k, diff, file_date, sha) -> int:
    cur = conn.execute("SELECT alert_id FROM reporting_alerts WHERE correction_id = %s AND closed_at IS NULL",
                       (k["correction_id"],)).fetchone()
    if cur is not None:                                          # still differs in a newer file: keep one row
        conn.execute("UPDATE reporting_alerts SET found = %s, file_sha256 = %s, file_date = %s, rechecked_at = now() "
                     "WHERE alert_id = %s", (diff["found"], sha, file_date, cur["alert_id"]))
        return 0
    a = conn.execute(
        "INSERT INTO reporting_alerts (tenant_id, case_id, correction_id, cra, account_number, kind, field, month, "
        "expected, found, file_sha256, file_date) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING alert_id",
        (tenant_id, k["case_id"], k["correction_id"], k["cra"], k["account_number"], diff["kind"], diff["field"],
         diff["month"], diff["expected"], diff["found"], sha, file_date)).fetchone()
    append_event(conn, tenant_id=tenant_id, case_id=k["case_id"], event_type="REREPORTING_ALERT_OPENED",
                 actor_type=ActorType.SYSTEM, actor_id=SYSTEM, actor_role=None,
                 payload={"alert_id": a["alert_id"], "correction_id": k["correction_id"], "cra": k["cra"],
                          "file_sha256": sha, **diff})
    return 1


def _close_alert(conn, tenant_id, k, file_date, sha) -> int:
    a = conn.execute("UPDATE reporting_alerts SET closed_at = now(), closed_file_date = %s WHERE correction_id = %s "
                     "AND closed_at IS NULL RETURNING alert_id", (file_date, k["correction_id"])).fetchone()
    if a is None:
        return 0
    append_event(conn, tenant_id=tenant_id, case_id=k["case_id"], event_type="REREPORTING_ALERT_CLOSED",
                 actor_type=ActorType.SYSTEM, actor_id=SYSTEM, actor_role=None,
                 payload={"alert_id": a["alert_id"], "correction_id": k["correction_id"], "file_sha256": sha})
    return 1


def _sor_follow(conn, tenant_id: str, case_id: str) -> None:
    """The SoR instruction follows its CRA rows: all confirmed -> confirmed; any mismatch -> mismatch."""
    rows = co.for_case(conn, tenant_id=tenant_id, case_id=case_id)
    t = co.tally(rows)
    cur = [r for r in rows if r["package_version"] == t["version"] and r["state"] != "CANCELLED"]
    cras = [r for r in cur if r["cra"]]
    sor = next((r for r in cur if r["channel"] == "SOR_UPDATE_INSTRUCTION"), None)
    if sor is None or not cras:
        return
    if all(r["state"] == "CONFIRMED_NEXT_CYCLE" for r in cras):
        new = "CONFIRMED_NEXT_CYCLE"
    elif any(r["state"] == "MISMATCH_NEXT_CYCLE" for r in cras):
        new = "MISMATCH_NEXT_CYCLE"
    else:
        return
    co.set_state(conn, tenant_id=tenant_id, correction_id=sor["correction_id"], state=new,
                 actor_type=ActorType.SYSTEM, actor_id=SYSTEM)


# ---------------------------------------------------------------- alerts: queries and supervisor actions
ACTION_ROLES = ("SUPERVISOR", "ADMIN")
MIN_NOTE = 10


class AlertError(ValueError):
    def __init__(self, msg: str, field: str | None = None):
        super().__init__(msg)
        self.field = field


class AlertForbidden(PermissionError):
    pass


def open_alerts(conn, *, tenant_id: str, case_id: str | None = None) -> list[dict]:
    q = "SELECT * FROM reporting_alerts WHERE tenant_id = %s AND closed_at IS NULL"
    args: list = [tenant_id]
    if case_id:
        q += " AND case_id = %s"
        args.append(case_id)
    return [dict(r) for r in conn.execute(q + " ORDER BY file_date, alert_id", args).fetchall()]


def alerts_for_case(conn, *, tenant_id: str, case_id: str) -> list[dict]:
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM reporting_alerts WHERE tenant_id = %s AND case_id = %s ORDER BY alert_id",
        (tenant_id, case_id)).fetchall()]
    for r in rows:
        r["notes"] = [dict(n) for n in conn.execute(
            "SELECT * FROM reporting_alert_notes WHERE alert_id = %s ORDER BY note_id", (r["alert_id"],)).fetchall()]
    return rows


def add_note(conn, *, tenant_id: str, alert_id: int, kind: str, text: str, actor_id: str, actor_role: str) -> dict:
    """Acknowledge or Raise with client. Neither closes the alert (PM ruling 2026-12-06)."""
    if actor_role not in ACTION_ROLES:
        raise AlertForbidden("only a supervisor or admin can act on a re-reporting alert")
    if kind not in ("ACKNOWLEDGE", "RAISE_WITH_CLIENT"):
        raise AlertError("unknown action")
    text = (text or "").strip()
    field = "ack_text" if kind == "ACKNOWLEDGE" else "raise_text"
    if len(text) < MIN_NOTE:
        raise AlertError(f"Write at least {MIN_NOTE} characters (you wrote {len(text)}).", field=field)
    with conn.transaction():
        a = conn.execute("SELECT * FROM reporting_alerts WHERE tenant_id = %s AND alert_id = %s FOR UPDATE",
                         (tenant_id, alert_id)).fetchone()
        if a is None or a["closed_at"] is not None:
            raise AlertError("This alert is closed or does not exist.", field=field)
        n = conn.execute("INSERT INTO reporting_alert_notes (alert_id, tenant_id, kind, text, by_user, by_role) "
                         "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                         (alert_id, tenant_id, kind, text, actor_id, actor_role)).fetchone()
        if kind == "RAISE_WITH_CLIENT":
            conn.execute("UPDATE reporting_alerts SET raised_at = now(), raised_by = %s, raised_text = %s "
                         "WHERE alert_id = %s", (actor_id, text, alert_id))
        append_event(conn, tenant_id=tenant_id, case_id=a["case_id"],
                     event_type="REREPORTING_ALERT_" + ("ACKNOWLEDGED" if kind == "ACKNOWLEDGE" else "RAISED_WITH_CLIENT"),
                     actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=actor_role,
                     payload={"alert_id": alert_id, "text": text})
    return dict(n)


def raised_for_client(conn, *, tenant_id: str) -> list[dict]:
    """Open alerts raised with the client: the portal's Needs your action items."""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM reporting_alerts WHERE tenant_id = %s AND closed_at IS NULL AND raised_at IS NOT NULL "
        "ORDER BY raised_at, alert_id", (tenant_id,)).fetchall()]


def mismatched_cases(conn, *, tenant_id: str) -> int:
    """AC-57.4 / UX-57.5: cases with a correction that did not hold next cycle (own tenant only)."""
    return conn.execute("SELECT count(DISTINCT case_id) AS n FROM cra_corrections WHERE tenant_id = %s "
                        "AND cra IS NOT NULL AND state = 'MISMATCH_NEXT_CYCLE'", (tenant_id,)).fetchone()["n"]
