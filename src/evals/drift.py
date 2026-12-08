"""Label drift on a frozen set (PM ruling 2026-12-08). SYNTHETIC LABELS ONLY.

t1_frozen_v2 was labelled before the PM rulings of 2026-12-08 and is never edited. Its cases are regenerated
(same seed) under the CURRENT label rules (`synthgen.label_rules`) and compared case by case with the frozen labels.
A case whose gold outcome, escalation reasons or corrections differ is "label drift": the frozen label and the
current rules disagree. Drift is reported apart from errors (in the stored run JSON and on the R-59 scorecard); it
does not change the error list or the paired no-new-errors check, which stay comparable with the stored baseline.
"""
from __future__ import annotations

import json
from pathlib import Path


def _key(label: dict) -> tuple:
    g = label["gold"]
    return (g["outcome"], tuple(sorted(g.get("escalation_reasons") or ())),
            json.dumps(g.get("corrections"), sort_keys=True, default=str))


def label_drift(set_dir: Path, frozen_labels: dict[str, dict], seed: int, errors: dict | None = None) -> dict:
    """{count, case_ids, outcome_changed, errors_on_drift_cases, label_rules_frozen, label_rules_current, note}."""
    from synthgen import label_rules, v2
    current = {l["case_id"]: l for l in v2.generate(seed)["labels"]}     # CURRENT label rules (the default)
    ids = sorted(c for c, l in frozen_labels.items() if c in current and _key(l) != _key(current[c]))
    missing = sorted(set(frozen_labels) - set(current))
    return {
        "set": Path(set_dir).name, "count": len(ids), "case_ids": ids,
        "outcome_changed": sorted(c for c in ids if frozen_labels[c]["gold"]["outcome"] != current[c]["gold"]["outcome"]),
        "not_regenerated": missing,
        "errors_on_drift_cases": sorted(c for c in ids if c in (errors or {})),
        "label_rules_frozen": label_rules.V2_FROZEN, "label_rules_current": label_rules.CURRENT,
        "note": "Frozen labels predate the PM rulings of 2026-12-08 and are not edited; these cases are where the "
                "current label rules disagree with them. Reported apart from errors; the error list is unchanged.",
    }
