"""R-55 furnishing record per CRA (mock SoR): AC-55.1 to AC-55.3 (docs/product/roadmap-2026-12.md §4)."""
from __future__ import annotations

import collections
import json
from datetime import datetime, timezone
from pathlib import Path

import jsonschema

from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.investigation import log as inv
from disputes.web import casedata as cd
from disputes.workflow import pipeline
from synthgen import cli, furnishing, generator, vocab
from synthgen.v1 import generator as g1
from test_agents_helpers import FIXTURES

SRC = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((SRC / "synthgen" / "schemas" / "sor_furnishing.schema.json").read_text())
SETS = [SRC / "data" / "fixtures" / "seed20261019_n200", SRC / "data" / "fixtures" / "v1_seed20261107_n200",
        SRC / "data" / "fixtures" / "guided_v1", SRC / "data" / "evals" / "t1_frozen_v1"]


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


# ---------------------------------------------------------------- AC-55.1 determinism
def test_same_seed_gives_byte_identical_furnishing_files(tmp_path):
    for n, gen, write in ((150, generator.generate, cli.write_set), (150, g1.generate, cli.write_set_v1)):
        m1 = write(tmp_path / f"a{n}{gen.__module__}", 7, gen(7, n))
        m2 = write(tmp_path / f"b{n}{gen.__module__}", 7, gen(7, n))
        assert m1["files_sha256"]["sor_furnishing.jsonl"] == m2["files_sha256"]["sor_furnishing.jsonl"]
    assert generator.generate(7, 100)["furnishing"] != generator.generate(8, 100)["furnishing"]


def test_existing_fixture_files_are_unchanged_by_r55():
    """R-55 adds a file; the accounts and ACDVs (and so every evidence hash) are untouched."""
    data = generator.generate(5, 100)
    assert set(data) == {"acdvs", "accounts", "labels", "furnishing"}
    assert all("furnished_to" not in a for a in data["accounts"])


# ---------------------------------------------------------------- AC-55.2 coverage and schema
def test_every_account_has_a_cra_and_the_sending_cra_is_always_furnished():
    v = jsonschema.Draft202012Validator(SCHEMA)
    for d in SETS:
        recs = {r["account_number"]: r for r in _jsonl(d / "sor_furnishing.jsonl")}
        accts = _jsonl(d / "sor_accounts.jsonl")
        assert set(recs) == {a["account_number"] for a in accts}, d
        assert [e.message for r in recs.values() for e in v.iter_errors(r)] == [], d
        for e in _jsonl(d / "acdvs.jsonl"):
            a = e["acdv"]
            if a.get("account_number") in recs and a.get("cra") in vocab.CRAS:
                assert a["cra"] in recs[a["account_number"]]["furnished_to"], (d, e["case_id"])


def test_mix_is_close_to_70_20_10_by_default():
    recs = generator.generate(20261019, 400)["furnishing"]
    share = collections.Counter(len(r["furnished_to"]) for r in recs)
    n = len(recs)
    assert abs(share[3] / n - 0.70) < 0.08 and abs(share[2] / n - 0.20) < 0.08 and share[1] / n < 0.16
    assert all(r["synthetic"] is True and r["schema_status"] == "placeholder" for r in recs)


def test_mix_is_configurable_but_never_drops_the_sending_cra():
    accts = [{"account_number": f"SYNACCT{i:010d}", "cycles": []} for i in range(50)]
    envs = [{"acdv": {"account_number": a["account_number"], "cra": vocab.CRAS[i % 3]}} for i, a in enumerate(accts)]
    recs = furnishing.build(accts, envs, "k", mix=((1, 1.0),))
    assert all(r["furnished_to"] == [vocab.CRAS[i % 3]] for i, r in enumerate(recs))
    twice = furnishing.build(accts, envs + [{"acdv": {"account_number": accts[0]["account_number"],
                                                      "cra": vocab.CRAS[1]}}], "k", mix=((1, 1.0),))
    assert twice[0]["furnished_to"] == sorted({vocab.CRAS[0], vocab.CRAS[1]})


# ---------------------------------------------------------------- contract
def test_contract_returns_values_per_cra_or_none():
    sor = MockSystemOfRecord(FIXTURES / "sor_accounts.jsonl")
    acct = _jsonl(FIXTURES / "sor_accounts.jsonl")[0]
    f = sor.get_furnishing(acct["account_number"])
    assert set(f["by_cra"]) == set(f["furnished_to"])
    last = acct["cycles"][-1]
    for cra, cycles in f["by_cra"].items():
        assert cycles[-1]["cycle_month"] == last["cycle_month"]
        assert cycles[-1]["reported_rating"] == last["reported_rating"] and cycles[-1]["balance"] == last["balance"]
    assert sor.get_furnishing("SYNACCT0000000000") is None


def test_sor_without_a_furnishing_file_returns_none(tmp_path):
    (tmp_path / "sor_accounts.jsonl").write_text((FIXTURES / "sor_accounts.jsonl").read_text())
    sor = MockSystemOfRecord(tmp_path / "sor_accounts.jsonl")
    assert sor.get_furnishing(_jsonl(FIXTURES / "sor_accounts.jsonl")[0]["account_number"]) is None


# ---------------------------------------------------------------- AC-55.3 evidence item + investigation step
def _run(conn, tenant, env, sor_path=FIXTURES / "sor_accounts.jsonl"):
    cfg = defaults()
    deps = pipeline.default_deps(MockSystemOfRecord(sor_path), OfflineLlmClient(), cfg)
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    return pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env), deps=deps, cfg=cfg, now=now)


def _first_ready(conn, tenant, sor_path=FIXTURES / "sor_accounts.jsonl"):
    for env in sorted(_jsonl(FIXTURES / "acdvs.jsonl"), key=lambda e: e["fixture_meta"]["ingest_date"]):
        res = _run(conn, tenant, env, sor_path)
        if res.case_id and repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)["state"] == "DRAFT_READY":
            return env, res.case_id
    raise AssertionError("no DRAFT_READY case")


def test_furnishing_record_is_an_evidence_item_and_a_required_step(conn, tenant):
    env, cid = _first_ready(conn, tenant)
    conn.commit()
    b = cd.load_bundle(conn, tenant_id=tenant, case_id=cid)
    gathered = [e for e in repo.audit_events_for_case(conn, tenant_id=tenant, case_id=cid)
                if e["event_type"] == "EVIDENCE_GATHERED"][-1]["payload"]["items"]
    item = next(i for i in gathered if i["evidence_id"] == "EV-FURNISHING")
    assert len(item["sha256"]) == 64 and item["source"] == "mock_sor"
    steps = [s for s in inv.steps_for(conn, tenant_id=tenant, case_id=cid) if s["step_type"] == "FURNISHING_RECORD"]
    assert len(steps) == 1 and steps[0]["result"] == "FOUND" and steps[0]["evidence_ids"] == ["EV-FURNISHING"]
    assert env["acdv"]["cra"] in steps[0]["detail"]
    assert "FURNISHING_RECORD" in {e["step_type"] for e in inv.checklist(["PAYMENT_HISTORY"], has_letter=False)}
    assert cd.missing_steps(b) == []


def test_no_furnishing_record_is_a_not_found_step(conn, tenant, tmp_path):
    """The same case that reaches DRAFT_READY with its furnishing record logs FURNISHING_RECORD NOT_FOUND without
    it, and (rules 2.1.0, R-54.NOTHING_FOUND) the proposal escalates EVIDENCE_MISSING naming the step."""
    from disputes.db.core import ensure_tenant
    env, _ = _first_ready(conn, tenant)
    conn.commit()
    other = "synthetic-tenant-1"
    ensure_tenant(conn, other, "Second Lender (SYNTHETIC)")
    conn.commit()
    (tmp_path / "sor_accounts.jsonl").write_text((FIXTURES / "sor_accounts.jsonl").read_text())
    cfg = defaults()
    deps = pipeline.default_deps(MockSystemOfRecord(tmp_path / "sor_accounts.jsonl"), OfflineLlmClient(), cfg)
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=other, dispute=acdv_to_dispute(env, tenant_id=other), deps=deps,
                                   cfg=cfg, now=now)
    conn.commit()
    cid = res.case_id
    steps = [s for s in inv.steps_for(conn, tenant_id=other, case_id=cid) if s["step_type"] == "FURNISHING_RECORD"]
    assert [s["result"] for s in steps] == ["NOT_FOUND"]
    assert "no furnishing record" in steps[0]["detail"]
    case = repo.get_case(conn, tenant_id=other, case_id=cid)
    assert case["state"] == "ESCALATED" and case["proposed_outcome"] == "ESCALATED"
    assert "EVIDENCE_MISSING" in case["escalation_reasons"]
    ev = [e for e in repo.audit_events_for_case(conn, tenant_id=other, case_id=cid)
          if e["event_type"] == "RULE_EVALUATED"][-1]["payload"]
    assert any(f["rule_id"] == "R-54.NOTHING_FOUND.FURNISHING_RECORD" and f["result"] == "EVIDENCE_MISSING"
               for f in ev["firings"])
