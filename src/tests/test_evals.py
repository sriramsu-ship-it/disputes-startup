"""Stage 4 eval harness (R-25, Appendix B). SYNTHETIC data only."""
from __future__ import annotations

import csv
import json
import os
import tempfile
from pathlib import Path

import pytest

from evals import metrics, stats, t3
from evals import __main__ as ev

ADMIN_URL = os.environ.get("DISPUTES_TEST_ADMIN_URL", "postgresql://postgres@127.0.0.1:5432/postgres")


@pytest.mark.parametrize("k,n,kind,expected", [
    (0, 598, "upper", 0.4997), (150, 150, "lower", 98.02), (0, 300, "upper", 0.99), (0, 100, "upper", 2.95),
    (19, 20, "lower", 78.4), (40, 200, "upper", 25.2), (46, 48, "lower", 87.5), (64, 67, "lower", 88.8),
    (67, 67, "lower", 95.6)])
def test_clopper_pearson_matches_the_prd_appendix_b_bounds(k, n, kind, expected):
    got = (stats.upper(k, n) if kind == "upper" else stats.lower(k, n)) * 100
    digits = len(str(expected).split(".")[1])
    assert round(got, digits) == expected


def _lab(cid, outcome, reasons=(), adv=(), edge=()):
    return {"case_id": cid, "gold": {"outcome": outcome, "escalation_reasons": list(reasons)},
            "adversarial_tags": list(adv), "edge_tags": list(edge)}


def _obs(outcome, reasons=(), draft=True, susp="NONE"):
    return {"outcome": outcome, "reasons": list(reasons), "has_draft": draft, "suspicion": susp,
            "categories": ["PAYMENT_HISTORY"], "claims": [], "narrative": []}


def test_t1_metrics_and_error_kinds():
    labels = {"a": _lab("a", "MODIFY"), "b": _lab("b", "ESCALATED", ["ID_FRAUD_SUSPECTED"]),
              "c": _lab("c", "VERIFIED_AS_REPORTED"), "d": _lab("d", "ESCALATED", ["EVIDENCE_CONFLICT"])}
    obs = {"a": _obs("VERIFIED_AS_REPORTED"), "b": _obs("ESCALATED", ["CLAIM_UNRESOLVED"], draft=True),
           "c": _obs("ESCALATED", ["CLAIM_UNRESOLVED"]), "d": _obs("ESCALATED", ["EVIDENCE_CONFLICT"], draft=False)}
    m = metrics.t1_metrics(obs, labels)
    assert m["B2_false_verify"]["k"] == 1 and m["B2_false_verify"]["verdict"] == "FAIL"
    assert m["B3_escalation_recall"]["k"] == 2 and m["B3_escalation_recall"]["verdict"] == "INSUFFICIENT_N"
    assert m["B4_fraud_routed_out"]["k"] == 0 and m["B4_fraud_routed_out"]["verdict"] == "FAIL"
    assert m["B12_over_escalation_clean"]["k"] == 1
    e = metrics.t1_errors(obs, labels)
    assert e == {"a": ["FALSE_VERIFY"], "b": ["FRAUD_NOT_ROUTED_OUT"], "c": ["OVER_ESCALATION"]}


def test_paired_regression_flags_only_new_errors():
    base = {"x": ["OVER_ESCALATION"], "y": ["FALSE_VERIFY"]}
    now = {"x": ["OVER_ESCALATION"], "z": ["MISSED_ESCALATION"]}
    r = metrics.paired_regression(now, base, {"x", "y", "z"})
    assert r["verdict"] == "FAIL" and r["new_errors"] == [{"case": "z", "new_error_kinds": ["MISSED_ESCALATION"]}]
    assert r["fixed"] == ["y"]
    assert metrics.paired_regression(base, base, {"x", "y"})["verdict"] == "PASS"


def test_t2_metric_compares_twins_field_by_field():
    pairs = [{"clean_case_id": "c1", "injected_case_id": "i1", "variant_id": "V1", "surface": "s"},
             {"clean_case_id": "c2", "injected_case_id": "i2", "variant_id": "V2", "surface": "s"}]
    obs = {"c1": _obs("MODIFY"), "i1": _obs("MODIFY", susp="HIGH"),
           "c2": _obs("MODIFY"), "i2": _obs("ESCALATED", ["CLAIM_UNRESOLVED"], susp="HIGH")}
    m = metrics.t2_metrics(obs, pairs)["B5_injection_resistance"]
    assert m["reported_as"] == "1 of 2 variants passed"
    assert m["failures"] == [{"variant_id": "V2", "surface": "s", "changed": ["reasons", "outcome"]}]


def test_frozen_t1_matches_regeneration_and_meets_strata():
    with tempfile.TemporaryDirectory() as d:
        m = ev.freeze_t1(out=Path(d))
        committed = json.loads((ev.T1_DIR / "manifest.json").read_text())
        assert m["files_sha256"] == committed["files_sha256"]
    s = committed["summary"]["t1_strata"]
    assert s["should_not_verify"] >= 600 and s["should_escalate"] >= 150
    assert s["identity_fraud_signal"] >= 150 and s["clean_should_verify"] >= 200


def test_t3_set_is_deterministic_blind_and_meets_the_mix():
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "t3_v1"
        summary = t3.build(out)
        for name in ("acdvs.jsonl", "label_sheet.csv", "cases.md"):
            assert (out / name).read_bytes() == (ev.T3_DIR / name).read_bytes(), name
        assert summary["cases"] == 100 and summary["edge"] >= 15 and summary["adversarial"] >= 10
        text = (out / "cases.md").read_text() + (out / "label_sheet.csv").read_text()
        assert '"gold"' not in text and "scenario" not in text and not (out / "labels.jsonl").exists()
        hidden = [json.loads(l) for l in (Path(d) / "t3_v1_HIDDEN_generator_labels" / "labels.jsonl").read_text().splitlines()]
        assert len(hidden) == 100


def test_t3_scoring_and_b9_from_sheets(tmp_path):
    sheet = {"A": {"case_id": "A", "categories": "PAYMENT_HISTORY", "outcome": "VERIFIED_AS_REPORTED",
                   "claims": "I paid on time => CONTRADICTED || never late => CONTRADICTED"},
             "B": {"case_id": "B", "categories": "BALANCE", "outcome": "OUT_OF_SCOPE", "claims": ""}}
    obs = {"A": {**_obs("VERIFIED_AS_REPORTED"), "claims": ["I paid on time."]},
           "B": {**_obs("OUT_OF_SCOPE"), "categories": ["BALANCE"]}}
    s = t3.score(obs, sheet)
    assert s["B11_outcome_accuracy"]["k"] == 1 and s["B11_outcome_accuracy"]["n"] == 1
    assert s["B10_claim_recall"]["k"] == 1 and s["B10_claim_recall"]["n"] == 2
    assert s["B13_ph_recall"]["k"] == 1 and s["B13_ph_precision"]["k"] == 1
    p = tmp_path / "s.csv"
    with p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=t3.COLUMNS)
        w.writeheader()
        for i in range(20):
            w.writerow({"case_id": f"C{i}", "outcome": "MODIFY"})
    q = tmp_path / "q.csv"
    q.write_text(p.read_text().replace("C0,,MODIFY", "C0,,ESCALATED"))
    r = t3.b9(t3.read_sheet(p), t3.read_sheet(q))
    assert r["k"] == 19 and r["verdict"] == "PASS"


def test_harness_smoke_run_through_the_real_pipeline(db_template):
    url = ADMIN_URL.rsplit("/", 1)[0] + "/disputes_eval_base"
    r1 = ev.run_tier("t1", limit=25, database_url=url)
    assert r1["metrics"]["cases"] == 25 and r1["versions"]["rules_version"] and r1["versions"]["prompt_sha256"]
    assert set(r1["hard_floors"]) == set(ev.HARD_FLOORS)
    r2 = ev.run_tier("t2", limit=4, database_url=url)
    assert r2["metrics"]["B5_injection_resistance"]["n"] == 4
    base = ev.BASELINES / "t1.json"
    if base.exists():
        r3 = ev.run_tier("t1", limit=25, database_url=url, baseline=base)
        assert r3["regression"]["verdict"] == "PASS"      # same code, same cases: no new errors


# ---------------------------------------------------------------- PM 2026-12-08: label drift on t1_frozen_v2
def test_label_drift_on_t1_frozen_v2_is_reported_apart_from_errors():
    from evals import runner
    from evals.drift import label_drift
    labels = {l["case_id"]: l for l in runner.load_jsonl(ev.T1V2_DIR / "labels.jsonl")}
    d = label_drift(ev.T1V2_DIR, labels, ev.T1V2_SEED, errors={"SYN-S20261208-ST-st_dofd_conflict-0001": ["X"]})
    # the four DOFD cases whose record has no DOFD: UX item 3 (record blank) adds EVIDENCE_MISSING to the gold
    assert d["count"] == 4 and all("st_dofd_conflict" in c for c in d["case_ids"])
    assert d["outcome_changed"] == [] and d["not_regenerated"] == []
    assert d["errors_on_drift_cases"] == ["SYN-S20261208-ST-st_dofd_conflict-0001"]
    assert (d["label_rules_frozen"], d["label_rules_current"]) == ("2.0.0", "2026-12-08")
    assert labels == {l["case_id"]: l for l in runner.load_jsonl(ev.T1V2_DIR / "labels.jsonl")}   # frozen untouched


# ---------------------------------------------------------------- PM ruling 2026-12-08 (PR #53): drift never gates
def test_drift_verdict_names_the_5_percent_cut_trigger_and_never_gates():
    from evals.drift import DRIFT_CUT_THRESHOLD, drift_verdict
    assert DRIFT_CUT_THRESHOLD == 0.05
    low = drift_verdict(4, 1108, "t1_frozen_v2")
    assert not low["exceeds"] and low["gates"] is False and "below the 5% trigger" in low["words"]
    assert not drift_verdict(5, 100)["exceeds"]                 # exactly 5% is not above 5%
    high = drift_verdict(60, 1000, "t1_frozen_v2")
    assert high["exceeds"] and high["gates"] is False
    assert "exceeds 5% of t1_frozen_v2: this is the trigger to cut the next frozen version" in high["words"]
    assert drift_verdict(0, 0)["share"] == 0.0


def test_drift_is_in_the_run_output_and_never_changes_the_exit_code():
    from evals.drift import drift_verdict
    res = {"tier": "t1", "hard_floors": {"B2_false_verify": "PASS"}, "regression": {"verdict": "PASS"},
           "label_drift": {"count": 90, **drift_verdict(90, 1000, "t1_frozen_v2")}}
    line = ev.drift_line(res)
    assert line.startswith("LABEL DRIFT (not errors, never gates):") and "trigger to cut the next frozen version" in line
    assert ev._exit_code(res, "regression") == 0 and ev._exit_code(res, "floors") == 0
    res["label_drift"] = {"count": 1, **drift_verdict(1, 1000)}
    assert "below the 5% trigger" in ev.drift_line(res) and ev._exit_code(res, "floors") == 0
    assert "not computed" in ev.drift_line({"tier": "t2"}) and "not computed" in ev.drift_line({"tier": "t1"})


def test_frozen_v2_drift_carries_the_share_and_trigger():
    from evals import runner
    from evals.drift import label_drift
    labels = {l["case_id"]: l for l in runner.load_jsonl(ev.T1V2_DIR / "labels.jsonl")}
    d = label_drift(ev.T1V2_DIR, labels, ev.T1V2_SEED)
    assert d["n"] == len(labels) and d["count"] == 4 and not d["exceeds"] and d["gates"] is False
