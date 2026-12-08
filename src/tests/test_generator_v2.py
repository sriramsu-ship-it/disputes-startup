"""Generator v2 (batch 2): status, balance and multi-category strata with R-07 v2 oracle labels; v1 letters
relabelled under R-07 v2 without touching the frozen v1 files. ALL DATA SYNTHETIC."""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

import pytest

from evals import __main__ as ev
from synthgen import GENERATOR_VERSION, GENERATOR_VERSION_V2, balance, generator, multicat, oracle, status, v2
from synthgen.v1 import generator as g1


@pytest.fixture(scope="module")
def small():
    return v2.generate(4242, n_v1=200, per_status=2, per_balance=2, per_multi=2)


def test_versions_v0_v1_unchanged_v2_new():
    assert GENERATOR_VERSION == "0.1.0" and GENERATOR_VERSION_V2 == "2.0.0"


def test_scenarios_registered_in_the_generator():
    for name in list(status.STATUS_SCENARIOS) + list(balance.BALANCE_SCENARIOS) + list(multicat.MULTI_SCENARIOS):
        assert name in generator.SCENARIOS and name in generator.EXPECTED
    d = generator.build_case(11, 0, "mc_all_modify")
    env, acct, lab = generator.finish(d, 11, set())
    assert lab["generator_version"] == "2.0.0" and lab["gold"]["outcome"] == "MODIFY"
    assert {c.get("field", "payment_rating") for c in lab["gold"]["corrections"]} >= {"account_status"}


def test_finish_keeps_a_balance_stratum_ledger():
    d = generator.build_case(11, 1, "bal_verify")
    before = copy.deepcopy(d.account["transactions"])
    generator.finish(d, 11, set())
    assert d.account["balance_schema"] and d.account["transactions"] == before


def test_v2_generation_is_deterministic(small):
    again = v2.generate(4242, n_v1=200, per_status=2, per_balance=2, per_multi=2)
    assert json.dumps(small, sort_keys=True) == json.dumps(again, sort_keys=True)


def test_only_scenarios_out_of_scope_under_v1_are_relabelled(small):
    rel = [l for l in small["labels"] if "relabelled_from_v1" in l]
    assert rel and {l["scenario"] for l in rel} <= set(v2.RELABELLED)
    for l in rel:
        assert l["relabelled_from_v1"]["outcome"] in ("OUT_OF_SCOPE", "ESCALATED")
        assert "MULTI_ISSUE" not in l["gold"]["escalation_reasons"]


def test_default_mix_balance_scenario_relabelled_to_months_undetermined():
    """Label rules 2.0.0 (t1_frozen_v2): MONTHS_UNDETERMINED. Since PM ruling 2026-12-08 (1): the latest cycle on
    or before the date received is the reported cycle, so these legacy accounts (no balance fields) escalate
    EVIDENCE_MISSING and never MONTHS_UNDETERMINED."""
    from synthgen import label_rules
    with label_rules.use(label_rules.V2_FROZEN):
        data = g1.generate(99, 300, g1.MIXES["default"])
        v2._relabel_v1(data)
    bal = [l for l in data["labels"] if l["scenario"] == "balance"]
    assert bal and all(l["gold"]["outcome"] == "ESCALATED" and "MONTHS_UNDETERMINED" in l["gold"]["escalation_reasons"]
                       for l in bal)
    data = g1.generate(99, 300, g1.MIXES["default"])
    v2._relabel_v1(data)
    bal = [l for l in data["labels"] if l["scenario"] == "balance"]
    assert bal and all(l["gold"]["outcome"] == "ESCALATED" and l["gold"]["escalation_reasons"][-1:] == ["EVIDENCE_MISSING"]
                       and "MONTHS_UNDETERMINED" not in l["gold"]["escalation_reasons"] and l["gold"]["months_defaulted"]
                       for l in bal)


def test_parts_unique_ids_and_category_strata(small):
    assert set(small["parts"]) == {"v1_relabelled", "status", "balance", "multi_category"}
    assert len({a["account_number"] for a in small["accounts"]}) == len(small["accounts"])
    assert all(l["generator_version"] == "2.0.0" and e["generator_version"] == "2.0.0"
               for e, l in zip(small["acdvs"], small["labels"]))
    cats = {l["scenario"]: l["categories"] for l in small["labels"] if l["scenario"].startswith("mc_")}
    assert ["ACCOUNT_STATUS", "BALANCE"] in cats.values() and ["BALANCE", "PAYMENT_HISTORY"] in cats.values()
    assert ["ACCOUNT_STATUS", "BALANCE", "PAYMENT_HISTORY"] in cats.values()


@pytest.mark.parametrize("cats,codes,want", [
    (["BALANCE"], ["PLH-BAL-01"], "investigated"),
    (["ACCOUNT_STATUS", "PAYMENT_HISTORY"], ["PLH-ST-01", "PLH-PH-01"], "investigated"),
    (["OTHER"], ["PLH-OT-01"], "OUT_OF_SCOPE"),
    (["OTHER", "PAYMENT_HISTORY"], ["PLH-OT-01", "PLH-PH-01"], "MULTI_ISSUE"),
    (["BALANCE"], ["PLH-PH-01"], "CLASS_CONFLICT"),
])
def test_oracle_v2_routing(cats, codes, want):
    d = generator.build_case(5, 0, "ph_verify")
    env, acct, _ = generator.finish(d, 5, set())
    env["acdv"]["dispute_codes"] = codes
    g = oracle.derive_gold(env, acct, {"categories": cats, "claims": []}, set(), routing="v2")
    g1_ = oracle.derive_gold(env, acct, {"categories": cats, "claims": []}, set())
    if want == "investigated":
        assert g["outcome"] in ("ESCALATED", "MODIFY", "VERIFIED_AS_REPORTED") and "MULTI_ISSUE" not in g["escalation_reasons"]
        assert g["outcome"] != g1_["outcome"] or g["escalation_reasons"] != g1_["escalation_reasons"]
    elif want == "OUT_OF_SCOPE":
        assert g["outcome"] == "OUT_OF_SCOPE"
    else:
        assert g["outcome"] == "ESCALATED" and want in g["escalation_reasons"]
    with pytest.raises(ValueError):
        oracle.derive_gold(env, acct, {"categories": cats, "claims": []}, set(), routing="v3")


def test_committed_t1_frozen_v2_matches_regeneration_and_meets_strata():
    committed = json.loads((ev.T1V2_DIR / "manifest.json").read_text())
    with tempfile.TemporaryDirectory() as d:
        m = ev.freeze_t1_v2(out=Path(d))
    assert m["files_sha256"] == committed["files_sha256"]
    s = committed["summary"]
    assert s["t1_strata"]["should_not_verify"] >= 600 and s["t1_strata"]["should_escalate"] >= 150
    assert s["t1_strata"]["identity_fraud_signal"] >= 150 and s["t1_strata"]["clean_should_verify"] >= 200
    for cat in ("ACCOUNT_STATUS", "BALANCE"):
        assert s["category_strata"][cat]["should_not_verify"] >= ev.CATEGORY_SNV_MIN
    assert committed["generator_version"] == "2.0.0" and committed["seed"] == ev.T1V2_SEED


def test_freeze_refuses_to_overwrite_a_different_frozen_set(tmp_path):
    out = tmp_path / "t1_frozen_v2"
    out.mkdir()
    (out / "manifest.json").write_text(json.dumps({"files_sha256": {"acdvs.jsonl": "0" * 64}}))
    with pytest.raises(SystemExit):
        ev.freeze_t1_v2(out=out)
