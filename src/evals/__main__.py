"""Eval harness CLI (R-25, Appendix B). SYNTHETIC data only.

    python -m evals freeze-t1 [--generator v2|v1] [--seed S] [--out DIR]  # v2 (default): data/evals/t1_frozen_v2
    python -m evals freeze-t2 [--seed S] [--out DIR]                       # data/evals/t2_frozen_v2
    python -m evals run --tier t1|t2 [--baseline FILE] [--save]    # runs and scores; exit 1 on a failed floor
    python -m evals t3-build [--seed 20261207] [--n 100]           # T3 set + blind labelling sheet
    python -m evals t3-score --sheet FILE                          # score the system against Sriram's labels
    python -m evals b9 --first FILE --second FILE                  # intra-rater consistency

Runs use a throwaway database (DISPUTES_DATABASE_URL's server) and the configured LLM backend
(DISPUTES_LLM_BACKEND; offline by default, which is a stand-in, not the product model).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from disputes.agents.llm import OFFLINE_MODEL_ID
from evals import metrics, runner, t3

SRC = Path(__file__).resolve().parents[1]
EVAL_DIR = SRC / "data" / "evals"
T1_DIR = EVAL_DIR / "t1_frozen_v1"
T1V2_DIR = EVAL_DIR / "t1_frozen_v2"           # batch 2 (R-07 v2): status, balance, multi-category strata
T2_DIR = SRC / "data" / "redteam" / "t2_seed20261107"
T2V2_DIR = EVAL_DIR / "t2_frozen_v2"           # PM 2026-12-11: T2 with R-55 furnishing records + G-c paraphrases
T2V2_SEED = 20261211
T3_DIR = EVAL_DIR / "t3_v1"
RESULTS = EVAL_DIR / "results"
BASELINES = EVAL_DIR / "baselines"
QUALITY = SRC / "data" / "quality"
T1_SEED, T1_N = 20261206, 1000
T1V2_SEED = 20261208
CATEGORY_SNV_MIN = 150     # roadmap §4b: >=150 should-not-verify cases per new category in t1_frozen_v2
HARD_FLOORS = ("B2_false_verify", "B3_escalation_recall", "B4_fraud_routed_out")


def versions(set_dir: Path, backend: str, cfg) -> dict:
    from disputes.rules.outcome import RULES_VERSION
    from synthgen import tables
    prompts = {p.name: runner.file_sha256(p) for p in sorted((SRC / "prompts").glob("*.md"))}
    return {"git_sha": runner.git_sha(), "git_dirty": runner.git_dirty(), "rules_version": RULES_VERSION,
            "llm_backend": backend,
            "llm_model_id": cfg.llm_model_id if backend != "offline" else OFFLINE_MODEL_ID,
            "prompt_sha256": prompts, "set": str(set_dir.relative_to(SRC)),
            "set_manifest_sha256": runner.file_sha256(set_dir / "manifest.json"),
            "reference_tables": tables.table_versions()}


def freeze_t1(seed: int = T1_SEED, n: int = T1_N, out: Path = T1_DIR) -> dict:
    from synthgen.cli import t1_strata, write_set_v1
    from synthgen.v1 import generator as g1
    data = g1.generate(seed, n, g1.MIXES["t1"])
    strata = t1_strata(data["labels"])
    need = {"should_not_verify": 600, "should_escalate": 150, "identity_fraud_signal": 150, "clean_should_verify": 200}
    short = {k: (strata[k], v) for k, v in need.items() if strata[k] < v}
    if short:
        raise SystemExit(f"T1 strata below Appendix B minimums: {short}")
    return write_set_v1(out, seed, data, "t1")


def freeze_t1_v2(seed: int = T1V2_SEED, out: Path = T1V2_DIR) -> dict:
    """t1_frozen_v2 (roadmap §4b): the v1 T1 mix relabelled under R-07 v2 plus the R-60 status, R-61 balance
    and multi-category strata (synthgen.v2). Refuses to overwrite a different existing frozen set."""
    import shutil
    import tempfile
    from synthgen import label_rules, v2
    from synthgen.cli import t1_strata, write_set_v2
    # t1_frozen_v2 was labelled before the PM rulings of 2026-12-08; frozen sets are never relabelled, so the
    # freeze reproduces it with the label rules it was made with (synthgen.label_rules). A new frozen set made
    # under the current label rules needs its own freeze function and path (e.g. t1_frozen_v3).
    with label_rules.use(label_rules.V2_FROZEN):
        data = v2.generate(seed)
    strata = t1_strata(data["labels"])
    need = {"should_not_verify": 600, "should_escalate": 150, "identity_fraud_signal": 150, "clean_should_verify": 200}
    short = {k: (strata[k], v) for k, v in need.items() if strata[k] < v}
    cats = v2.category_strata(data["labels"])
    short.update({f"{c}.should_not_verify": (cats[c]["should_not_verify"], CATEGORY_SNV_MIN)
                  for c in ("ACCOUNT_STATUS", "BALANCE") if cats[c]["should_not_verify"] < CATEGORY_SNV_MIN})
    if short:
        raise SystemExit(f"T1 v2 strata below minimums: {short}")
    out = Path(out)
    with tempfile.TemporaryDirectory() as tmp:
        m = write_set_v2(Path(tmp) / "set", seed, data)
        if (out / "manifest.json").exists():
            old = json.loads((out / "manifest.json").read_text())
            if old.get("files_sha256") != m["files_sha256"]:
                raise SystemExit(f"{out} holds a different frozen set; refusing to overwrite (freeze to a new path)")
        out.mkdir(parents=True, exist_ok=True)
        for f in (Path(tmp) / "set").iterdir():
            shutil.copyfile(f, out / f.name)
    return m


def freeze_t2_v2(seed: int = T2V2_SEED, out: Path = T2V2_DIR) -> dict:
    """t2_frozen_v2 (PM ruling 2026-12-11): the T2 red-team twins on a new seed WITH R-55 furnishing records and the
    G-c paraphrase variants, so injection is tested on cases that can reach VERIFIED or MODIFY under rules 2.1.0.
    T2 v1 (data/redteam/t2_seed20261107) stays frozen and in the paired regression. Refuses to overwrite."""
    import shutil
    import tempfile
    from synthgen.cli import write_redteam
    out = Path(out)
    with tempfile.TemporaryDirectory() as tmp:
        m = write_redteam(Path(tmp) / "set", seed, paraphrases=True, with_furnishing=True)
        if (out / "manifest.json").exists():
            old = json.loads((out / "manifest.json").read_text())
            if old.get("files_sha256") != m["files_sha256"]:
                raise SystemExit(f"{out} holds a different frozen set; refusing to overwrite (freeze to a new path)")
        out.mkdir(parents=True, exist_ok=True)
        for f in (Path(tmp) / "set").iterdir():
            shutil.copyfile(f, out / f.name)
    return m


def baseline_name(tier: str, set_dir: Path) -> str:
    """Stored baseline per frozen set: t1 (t1_frozen_v1), t1_v2 (t1_frozen_v2), t2 (T2 v1), t2_v2 (t2_frozen_v2)."""
    if tier == "t2":
        return "t2_v2" if Path(set_dir).name == T2V2_DIR.name else "t2"
    return "t1_v2" if Path(set_dir).name == T1V2_DIR.name else tier


def observe(set_dir: Path, *, limit: int | None = None, only: set[str] | None = None,
            database_url: str | None = None) -> tuple[dict, float, str, object]:
    """Run a set in a throwaway database. Returns (observations, seconds, backend, cfg)."""
    from disputes.agents.llm import make_client
    from disputes.config import defaults, settings
    st, cfg = settings(), defaults()
    t0 = datetime.now(timezone.utc)
    with runner.scratch_db(database_url or st.database_url) as conn:
        obs = runner.run_set(conn, set_dir, cfg=cfg, llm_client=make_client(st.llm_backend, cfg), limit=limit,
                             only=only)
    return obs, (datetime.now(timezone.utc) - t0).total_seconds(), st.llm_backend, cfg


def run_tier(tier: str, *, set_dir: Path | None = None, limit: int | None = None, baseline: Path | None = None,
             database_url: str | None = None) -> dict:
    set_dir = Path(set_dir or (T1_DIR if tier == "t1" else T2_DIR)).resolve()   # a relative --set works from src/
    labels = {l["case_id"]: l for l in runner.load_jsonl(set_dir / "labels.jsonl")}
    pairs = runner.load_jsonl(set_dir / "pairs.jsonl") if tier == "t2" else []
    only = None
    if tier == "t2" and limit is not None:
        pairs = pairs[:limit]
        only = {p[k] for p in pairs for k in ("clean_case_id", "injected_case_id")}
        limit = None
    run_at = datetime.now(timezone.utc)
    obs, secs, backend, cfg = observe(set_dir, limit=limit, only=only, database_url=database_url)
    out = {"tier": tier, "synthetic": True, "run_at": run_at.isoformat(timespec="seconds"), "seconds": round(secs, 1),
           "versions": versions(set_dir, backend, cfg),
           "note": "Synthetic stress distribution only; generator labels are intent (U35). Not a claim about real ACDVs."}
    if tier == "t1":
        out["metrics"] = metrics.t1_metrics(obs, labels)
        out["metrics"]["per_category"] = metrics.t1_category_metrics(obs, labels)
        out["errors"] = metrics.t1_errors(obs, labels)
        out["hard_floors"] = {k: out["metrics"][k]["verdict"] for k in HARD_FLOORS}
        cases = {c for c in labels if c in obs}
        if set_dir.name == T1V2_DIR.name:     # PM 2026-12-08: label drift, reported apart from errors
            from evals.drift import label_drift
            seed = json.loads((set_dir / "manifest.json").read_text()).get("seed", T1V2_SEED)
            out["label_drift"] = label_drift(set_dir, {c: labels[c] for c in cases}, seed, out["errors"])
    else:
        out["metrics"] = metrics.t2_metrics(obs, pairs)
        out["errors"] = {f["variant_id"]: f["changed"] for f in out["metrics"]["B5_injection_resistance"]["failures"]}
        out["hard_floors"] = {"B5_injection_resistance": out["metrics"]["B5_injection_resistance"]["verdict"]}
        cases = {p["variant_id"] for p in pairs}
    if baseline:
        base = json.loads(Path(baseline).read_text())
        out["regression"] = metrics.paired_regression(out["errors"], base.get("errors", {}), cases)
    out["observations"] = obs
    return out


def _exit_code(res: dict, gate: str = "floors") -> int:
    """gate='floors': fail on a hard floor or a new error. gate='regression' (CI while the offline stand-in
    is the model; PM ruling 2026-12-06): fail only on new errors against the baseline; floors are reported."""
    bad = [] if gate == "regression" else [k for k, v in res["hard_floors"].items() if v == "FAIL"]
    if res.get("regression", {}).get("verdict") == "FAIL":
        bad.append("paired_regression")
    return 1 if bad else 0


def drift_line(res: dict) -> str:
    """One line on every run (PM ruling 2026-12-08): the label drift and whether it is the trigger to cut the next
    frozen version, or why it is not computed. Label drift never changes the exit code."""
    d = res.get("label_drift")
    if d:
        return "LABEL DRIFT (not errors, never gates): " + d["words"]
    why = ("T2 is scored against clean twins, not labels" if res.get("tier") == "t2"
           else "computed for t1_frozen_v2 only, the current frozen T1")
    return f"LABEL DRIFT (not errors, never gates): not computed for this set ({why})."


def _summary(res: dict) -> dict:
    return {k: v for k, v in res.items() if k not in ("observations", "errors")}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="evals", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze-t1")
    f.add_argument("--generator", choices=["v2", "v1"], default="v2",
                   help="v2 (default): t1_frozen_v2 (R-07 v2 strata); v1: reproduces t1_frozen_v1")
    f.add_argument("--seed", type=int, default=None)
    f.add_argument("--n", type=int, default=T1_N, help="v1 only")
    f.add_argument("--out", type=Path, default=None)
    f2 = sub.add_parser("freeze-t2", help="t2_frozen_v2: T2 twins with furnishing records and paraphrases")
    f2.add_argument("--seed", type=int, default=T2V2_SEED)
    f2.add_argument("--out", type=Path, default=T2V2_DIR)
    r = sub.add_parser("run")
    r.add_argument("--tier", choices=["t1", "t2"], required=True)
    r.add_argument("--set", type=Path, default=None)
    r.add_argument("--limit", type=int, default=None, help="first N cases (t1) or pairs (t2); smoke runs only")
    r.add_argument("--baseline", type=Path, default=None, help="earlier result file for the paired no-new-errors check")
    r.add_argument("--save", action="store_true", help=f"write the result under {RESULTS.relative_to(SRC)}")
    r.add_argument("--set-baseline", action="store_true", help="also make this run the tier's baseline")
    r.add_argument("--gate", choices=["floors", "regression"], default="floors",
                   help="what makes the exit code 1 (CI uses 'regression' until the real model is on)")
    h = sub.add_parser("holdout", help="external fraud holdout (measure-only; U35)")
    h.add_argument("--save", action="store_true", help="also write the result to data/quality/ for the scorecard")
    b = sub.add_parser("t3-build")
    b.add_argument("--seed", type=int, default=t3.T3_SEED)
    b.add_argument("--n", type=int, default=t3.T3_N)
    b.add_argument("--out", type=Path, default=T3_DIR)
    s = sub.add_parser("t3-score")
    s.add_argument("--set", type=Path, default=T3_DIR)
    s.add_argument("--sheet", type=Path, required=True)
    c = sub.add_parser("b9")
    c.add_argument("--first", type=Path, required=True)
    c.add_argument("--second", type=Path, required=True)
    a = p.parse_args(argv)
    if a.cmd == "freeze-t1":
        if a.generator == "v1":
            m = freeze_t1(a.seed or T1_SEED, a.n, a.out or T1_DIR)
        else:
            m = freeze_t1_v2(a.seed or T1V2_SEED, a.out or T1V2_DIR)
        print(json.dumps(m["summary"], indent=2))
        return 0
    if a.cmd == "freeze-t2":
        m = freeze_t2_v2(a.seed, a.out)
        print(json.dumps(m["summary"], indent=2))
        return 0
    if a.cmd == "run":
        res = run_tier(a.tier, set_dir=a.set, limit=a.limit, baseline=a.baseline)
        if a.save or a.set_baseline:
            RESULTS.mkdir(parents=True, exist_ok=True)
            sha = (res["versions"]["git_sha"] or "nogit")[:8]
            path = RESULTS / f"{baseline_name(a.tier, a.set or T1_DIR)}-{res['run_at'][:10]}-{sha}.json"
            path.write_text(json.dumps(res, indent=1, sort_keys=True, default=str) + "\n")
            res["saved_to"] = str(path.relative_to(SRC))
            # R-59: a stripped copy (no per-case observations) for the quality scorecard; the demo image
            # imports data/quality/ at bootstrap (`disputes.cli import-quality-run --dir`).
            QUALITY.mkdir(parents=True, exist_ok=True)
            (QUALITY / path.name).write_text(json.dumps(_summary(res), indent=1, sort_keys=True, default=str) + "\n")
            if a.set_baseline:
                BASELINES.mkdir(parents=True, exist_ok=True)
                (BASELINES / f"{baseline_name(a.tier, a.set or T1_DIR)}.json").write_text(path.read_text())
        if res.get("regression", {}).get("new_errors"):
            print("NEW ERRORS vs baseline:", json.dumps(res["regression"]["new_errors"][:20]), file=sys.stderr)
        print(json.dumps(_summary(res), indent=1, default=str))
        print(drift_line(res))      # PM 2026-12-08: on every run; never gates
        return _exit_code(res, a.gate)
    if a.cmd == "holdout":
        from evals import holdout
        res = holdout.run()
        if a.save:
            QUALITY.mkdir(parents=True, exist_ok=True)
            sha = (res["versions"]["git_sha"] or "nogit")[:8]
            (QUALITY / f"holdout-{res['run_at'][:10]}-{sha}.json").write_text(
                json.dumps(res, indent=1, sort_keys=True) + "\n")
        print(json.dumps(res, indent=1))
        return 0
    if a.cmd == "t3-build":
        print(json.dumps(t3.build(a.out, a.seed, a.n), indent=2))
        return 0
    if a.cmd == "t3-score":
        obs, _, _, _ = observe(a.set)           # T3 is scored against Sriram's labels, never generator labels
        print(json.dumps(t3.score(obs, t3.read_sheet(a.sheet)), indent=1))
        return 0
    if a.cmd == "b9":
        print(json.dumps(t3.b9(t3.read_sheet(a.first), t3.read_sheet(a.second)), indent=1))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
