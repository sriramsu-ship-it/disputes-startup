"""Label drift on a frozen set (PM ruling 2026-12-08). SYNTHETIC LABELS ONLY.

t1_frozen_v2 was labelled before the PM rulings of 2026-12-08 and is never edited. Its cases are regenerated
(same seed) under the CURRENT label rules (`synthgen.label_rules`) and compared case by case with the frozen labels.
A case whose gold outcome, escalation reasons or corrections differ is "label drift": the frozen label and the
current rules disagree. Drift is reported apart from errors (in the stored run JSON and on the R-59 scorecard); it
does not change the error list or the paired no-new-errors check, which stay comparable with the stored baseline.

PM ruling 2026-12-08 (PR #53): label drift never gates. It is reported on every run; when it exceeds 5% of the
frozen set, the report says that this is the trigger to cut the next frozen version (`drift_verdict`).
"""
from __future__ import annotations

import json
from pathlib import Path


def _key(label: dict) -> tuple:
    g = label["gold"]
    return (g["outcome"], tuple(sorted(g.get("escalation_reasons") or ())),
            json.dumps(g.get("corrections"), sort_keys=True, default=str))


DRIFT_CUT_THRESHOLD = 0.05      # PM ruling 2026-12-08: above 5% of a frozen set, cut the next frozen version


def drift_verdict(count: int, n: int, set_name: str = "the frozen set") -> dict:
    """{n, share, threshold, exceeds, gates, words}. Pure. `gates` is always False: drift never fails a run."""
    share = (count / n) if n else 0.0
    exceeds = share > DRIFT_CUT_THRESHOLD
    pct = f"{share * 100:.1f}%"
    words = (f"label drift {count} of {n} cases ({pct}) exceeds 5% of {set_name}: this is the trigger to cut the "
             "next frozen version. It does not gate this run." if exceeds else
             f"label drift {count} of {n} cases ({pct}) of {set_name}, below the 5% trigger to cut the next frozen "
             "version. It does not gate this run.")
    return {"n": n, "share": share, "threshold": DRIFT_CUT_THRESHOLD, "exceeds": exceeds, "gates": False,
            "words": words}


def label_drift(set_dir: Path, frozen_labels: dict[str, dict], seed: int, errors: dict | None = None) -> dict:
    """{count, case_ids, outcome_changed, errors_on_drift_cases, label_rules_frozen, label_rules_current, note}."""
    from synthgen import label_rules, v2
    current = {l["case_id"]: l for l in v2.generate(seed)["labels"]}     # CURRENT label rules (the default)
    ids = sorted(c for c, l in frozen_labels.items() if c in current and _key(l) != _key(current[c]))
    missing = sorted(set(frozen_labels) - set(current))
    return {
        "set": Path(set_dir).name, "count": len(ids), "case_ids": ids,
        **drift_verdict(len(ids), len(frozen_labels), Path(set_dir).name),
        "outcome_changed": sorted(c for c in ids if frozen_labels[c]["gold"]["outcome"] != current[c]["gold"]["outcome"]),
        "not_regenerated": missing,
        "errors_on_drift_cases": sorted(c for c in ids if c in (errors or {})),
        "label_rules_frozen": label_rules.V2_FROZEN, "label_rules_current": label_rules.CURRENT,
        "note": "Frozen labels predate the PM rulings of 2026-12-08 and are not edited; these cases are where the "
                "current label rules disagree with them. Reported apart from errors; the error list is unchanged.",
    }
