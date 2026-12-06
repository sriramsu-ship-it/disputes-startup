"""Demo health fixes (UX audit, 2026-12-06): runtime deps, fixture dates relative to today, one clock value."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from disputes import cli
from disputes.web.views import deadline_ruler

SRC = Path(__file__).resolve().parents[1]
V1 = SRC / "data" / "fixtures" / "v1_seed20261107_n200"


def test_runtime_requirements_include_every_module_the_worker_imports():
    req = (SRC / "requirements.txt").read_text()
    assert "\njsonschema==" in req      # disputes/agents/llm.py imports it on the worker's first job


def test_relative_dates_keep_order_offsets_and_end_today():
    envs = [json.loads(l) for l in (V1 / "acdvs.jsonl").read_text().splitlines() if l.strip()]
    latest = max(date.fromisoformat(e["fixture_meta"]["ingest_date"]) for e in envs)
    today = date(2026, 12, 7)
    moved = [cli._relative_dates(e, latest=latest, today=today, compress=0.2) for e in envs]
    ing = [date.fromisoformat(m["fixture_meta"]["ingest_date"]) for m in moved]
    assert max(ing) == today and min(ing) >= today - timedelta(days=30)
    orig = [date.fromisoformat(e["fixture_meta"]["ingest_date"]) for e in envs]
    for i in range(len(orig)):
        for j in range(len(orig)):
            if orig[i] < orig[j]:
                assert ing[i] <= ing[j]                  # monotone: a repeat never lands before its prior
    for e, m in zip(envs, moved):
        o, n = e["acdv"].get("response_due_date"), m["acdv"].get("response_due_date")
        try:
            gap_o = (date.fromisoformat(o) - date.fromisoformat(e["fixture_meta"]["ingest_date"])).days
        except (TypeError, ValueError):
            assert n == o                                 # malformed dates untouched
            continue
        assert (date.fromisoformat(n) - date.fromisoformat(m["fixture_meta"]["ingest_date"])).days == gap_o


def test_ingest_relative_to_today_enqueues_moved_dates(conn, tenant):
    today = date(2026, 12, 7)
    out = cli.ingest(conn, tenant_id=tenant, fixtures_dir=V1, relative_to=today)
    assert out["enqueued"] == 200
    p = [r["payload"] for r in conn.execute("SELECT payload FROM jobs WHERE tenant_id = %s", (tenant,))]
    assert all("as_of" in x for x in p)
    assert max(x["envelope"]["fixture_meta"]["ingest_date"] for x in p) == today.isoformat()


def test_ruler_chip_and_sentence_come_from_one_value():
    case = {"date_received": date(2026, 11, 1), "response_due_date": date(2026, 11, 20),
            "internal_target_date": date(2026, 11, 17), "clock_state": "ON_TRACK", "state": "DRAFT_READY"}
    r = deadline_ruler(case, today=date(2026, 12, 6))
    assert r["past_due"] and r["clock"] == "BREACHED"
    r = deadline_ruler({**case, "state": "SUBMITTED_STUB"}, today=date(2026, 12, 6))
    assert r["clock"] == "ON_TRACK"
    r = deadline_ruler(case, today=date(2026, 11, 5))
    assert not r["past_due"] and r["clock"] == "ON_TRACK"
