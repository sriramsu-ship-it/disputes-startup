"""R-57 synthetic next-cycle furnishing file. ALL OUTPUT IS SYNTHETIC.

Given a tenant's open CRA corrections (rows of cra_corrections joined with the case's account number), emit
what the client would furnish next cycle: one row per (CRA, account) carrying the corrected values, except a
seeded share (`rate`, default 10%) of corrections that regress: a corrected MODIFY value reverts to the
reported one, or a DELETEd account reappears. Background rows for uncorrected accounts are added so the file is
not only corrections. The injected regressions are returned separately (never written into the file) so a
test can check the alerts are exactly those (AC-57.1). Deterministic: random.Random keyed by seed and
correction_id; rows are sorted.

Row shape: {cra, account_number, payment_history: {YYYY-MM: rating}, fields: {field: {YYYY-MM: value}}}.
`fields` (batch 2, AC-60.4) carries every corrected field other than the payment rating: account_status,
date_opened, date_closed, date_paid, current_balance, amount_past_due. A blank value is "" (never null).
"""
from __future__ import annotations

import json
import random
from pathlib import Path

SCHEMA = "placeholder-cycle-0.1"
BANNER = "SYNTHETIC TEST DATA - NOT A REAL FURNISHING FILE. Placeholder schema (U6)."
DEFAULT_RATE = 0.10


def build(corrections: list[dict], *, tenant_id: str, cycle: str, file_date: str, seed: int,
          rate: float = DEFAULT_RATE, background: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """(lines, injected correction_ids). lines[0] is the header."""
    rows: dict[tuple[str, str], dict] = {}
    injected: list[str] = []
    for b in background or ():
        rows[(b["cra"], b["account_number"])] = {
            "cra": b["cra"], "account_number": b["account_number"],
            "payment_history": dict(b.get("payment_history") or {}),
            "fields": {f: {m: blank(v) for m, v in (ms or {}).items()} for f, ms in (b.get("fields") or {}).items()}}
    for k in sorted(corrections, key=lambda r: r["correction_id"]):
        rng = random.Random(f"{seed}:{k['correction_id']}")
        regress = rng.random() < rate
        key = (k["cra"], k["account_number"])
        if k["outcome"] == "DELETE":
            if regress:
                rows[key] = {"cra": k["cra"], "account_number": k["account_number"], "payment_history": {}, "fields": {}}
                injected.append(k["correction_id"])
            else:
                rows.pop(key, None)
            continue
        row = rows.setdefault(key, {"cra": k["cra"], "account_number": k["account_number"], "payment_history": {},
                                    "fields": {}})
        for c in k["changes"]:
            v = c["from"] if regress else c["to"]
            f = c.get("field") or "payment_rating"
            if f == "payment_rating":
                row["payment_history"][c["month"]] = v
            else:
                row.setdefault("fields", {}).setdefault(f, {})[c["month"]] = blank(v)
        if regress:
            injected.append(k["correction_id"])
    head = {"synthetic": True, "banner": BANNER, "schema_version": SCHEMA, "schema_status": "placeholder",
            "tenant_id": tenant_id, "cycle": cycle, "file_date": file_date}
    body = [rows[k] for k in sorted(rows)]
    return [head, *body], sorted(injected)


def blank(v):
    """The file's blank: "" (a correction to a blank date has to == ""; null is never written)."""
    return "" if v is None else v


def write(path: Path, lines: list[dict]) -> None:
    Path(path).write_text("".join(json.dumps(l, sort_keys=True) + "\n" for l in lines), encoding="utf-8")


def from_database(conn, *, tenant_id: str, cycle: str | None = None) -> list[dict]:
    """The tenant's open CRA corrections, in the shape build() takes (dev helper for the CLI)."""
    rows = conn.execute(
        "SELECT k.correction_id, k.cra, k.outcome, k.changes, k.effective_cycle, c.account_number "
        "FROM cra_corrections k JOIN cases c ON c.case_id = k.case_id AND c.tenant_id = k.tenant_id "
        "WHERE k.tenant_id = %s AND k.cra IS NOT NULL AND k.state IN ('GENERATED', 'MISMATCH_NEXT_CYCLE')",
        (tenant_id,)).fetchall()
    return [dict(r) for r in rows if cycle is None or r["effective_cycle"] <= cycle]
