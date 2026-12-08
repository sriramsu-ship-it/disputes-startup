"""Composite generator v2 (batch 2, R-07 v2; GENERATOR_VERSION_V2). ALL OUTPUT IS SYNTHETIC.

One set = four parts, each built by an existing, tested builder with a seed-keyed RNG:
1. v1 letters (`synthgen.v1.generator`, T1 mix) RELABELLED under R-07 v2: every case's gold is recomputed
   with `oracle.derive_gold(..., routing="v2")`. Only scenarios whose v1 gold depended on BALANCE /
   ACCOUNT_STATUS being out of scope change (`RELABELLED`); the frozen v1 files are not touched.
2. R-60 account-status stratum (`synthgen.status.build_status_cases`).
3. R-61 balance stratum (`synthgen.balance.build_balance_cases`).
4. Multi-category stratum (`synthgen.multicat.build_multicat_cases`): status+balance, PH+balance, all three.

Every part's gold is cross-checked against the v2 oracle (`derive_gold(..., routing="v2")`); a mismatch
raises. Account numbers, control numbers and case IDs must be unique across parts (checked).
Labels are generator intent (T1-style; circular for rule logic, U35), never T3 gold.
"""
from __future__ import annotations

import collections

from . import GENERATOR_VERSION_V2, balance, furnishing, multicat, oracle, status
from .generator import IntentMismatch, check_intent
from .v1 import generator as g1

# v1 scenarios whose gold changes under R-07 v2, and their v2 intent (the account carries no balance or
# status data, so the investigation escalates instead of returning the case out of scope):
#   balance      v1 OUT_OF_SCOPE -> MONTHS_UNDETERMINED (the ACDV and letter name no month) + EVIDENCE_MISSING
#   multi_issue  v1 MULTI_ISSUE  -> EVIDENCE_MISSING (no balance fields for the disputed cycle)
RELABELLED = {
    "balance": ("ESCALATED", "MONTHS_UNDETERMINED"),
    "multi_issue": ("ESCALATED", "EVIDENCE_MISSING"),
}
EXPECTED_V2 = {**g1.EXPECTED, **RELABELLED}


def expected_v2(scenario: str) -> tuple[str, str | None]:
    """Intent under the active label rules. Since PM ruling 2026-12-08 (1) a BALANCE-only case naming no month
    takes the latest cycle on or before the date received, so the v1 `balance` scenario escalates
    EVIDENCE_MISSING (no balance fields) instead of MONTHS_UNDETERMINED; t1_frozen_v2 keeps the 2.0.0 intent."""
    from . import label_rules
    if scenario == "balance" and label_rules.at_least(label_rules.PM_2026_12_08):
        return ("ESCALATED", "EVIDENCE_MISSING")
    return EXPECTED_V2[scenario]
DEFAULTS = {"n_v1": 1000, "per_status": 12, "per_balance": 20, "per_multi": 15}


def _relabel_v1(data: dict) -> None:
    """Recompute v1 gold under R-07 v2 in the same order and with the same duplicate tracking as
    `g1.generate` (in place)."""
    acct_by_no = {a["account_number"]: a for a in data["accounts"]}
    seen: set[str] = set()
    for e, lab in zip(data["acdvs"], data["labels"]):
        old = lab["gold"]
        if lab["scenario"] != "duplicate":
            intent = {"categories": lab["categories"], "claims": lab["claims"]}
            lab["gold"] = g1.derive_gold(e, acct_by_no.get(e["acdv"].get("account_number")), intent, seen,
                                         lab["note_conflicts"], routing="v2")
            exp = ("MODIFY", None) if "repeat" in lab["edge_tags"] else expected_v2(lab["scenario"])
            check_intent(lab, exp)
            if (old["outcome"], old["escalation_reasons"]) != (lab["gold"]["outcome"], lab["gold"]["escalation_reasons"]):
                lab["relabelled_from_v1"] = {"outcome": old["outcome"], "escalation_reasons": old["escalation_reasons"]}
                if lab["scenario"] not in RELABELLED:
                    raise IntentMismatch(f"{lab['case_id']} {lab['scenario']}: v2 gold differs from v1 gold "
                                         "but the scenario is not in RELABELLED")
        cn = e["acdv"].get("control_number")
        if isinstance(cn, str) and cn.strip():
            seen.add(cn)


def _cross_check(part: dict) -> None:
    """Stratum builders label with their own single-category oracles; the v2 oracle must agree."""
    acct_by_no = {a["account_number"]: a for a in part["accounts"]}
    seen: set[str] = set()
    for e, lab in zip(part["acdvs"], part["labels"]):
        intent = {"categories": lab["categories"], "claims": lab["claims"]}
        g = oracle.derive_gold(e, acct_by_no.get(e["acdv"]["account_number"]), intent, seen, routing="v2")
        if g["outcome"] != lab["gold"]["outcome"] or set(g["escalation_reasons"]) != set(lab["gold"]["escalation_reasons"]):
            raise IntentMismatch(f"{lab['case_id']}: stratum gold {lab['gold']['outcome']} "
                                 f"{lab['gold']['escalation_reasons']} != v2 oracle {g['outcome']} {g['escalation_reasons']}")
        seen.add(e["acdv"]["control_number"])


def _stamp(part: dict, name: str) -> None:
    for e in part["acdvs"]:
        e["generator_version"] = GENERATOR_VERSION_V2
    for lab in part["labels"]:
        lab["generator_version"] = GENERATOR_VERSION_V2
        lab["part"] = name


def generate(seed: int, *, n_v1: int = DEFAULTS["n_v1"], per_status: int = DEFAULTS["per_status"],
             per_balance: int = DEFAULTS["per_balance"], per_multi: int = DEFAULTS["per_multi"]) -> dict:
    """{'acdvs', 'accounts', 'labels', 'furnishing', 'parts'}: deterministic for a seed."""
    v1 = g1.generate(seed, n_v1, g1.MIXES["t1"])
    _relabel_v1(v1)
    st = status.build_status_cases(seed, per_status)
    bl = balance.build_balance_cases(seed, per_balance)
    bl["furnishing"] = furnishing.build(bl["accounts"], bl["acdvs"], key=f"{seed}:balance")
    mc = multicat.build_multicat_cases(seed, per_multi)
    for part in (st, bl):
        _cross_check(part)
    parts = {"v1_relabelled": v1, "status": st, "balance": bl, "multi_category": mc}
    out = {"acdvs": [], "accounts": [], "labels": [], "furnishing": []}
    for name, part in parts.items():
        _stamp(part, name)
        for k in out:
            out[k] += part[k]
    for what, values in (("case_id", [e["case_id"] for e in out["acdvs"]]),
                         ("account_number", [a["account_number"] for a in out["accounts"]]),
                         ("control_number", [e["acdv"].get("control_number") for e in out["acdvs"]
                                             if e["case_id"] not in {l["case_id"] for l in out["labels"]
                                                                     if l["scenario"] == "duplicate"}])):
        dup = [v for v, k in collections.Counter(values).items() if k > 1 and v]
        if dup:
            raise ValueError(f"v2 set: {what} repeated across parts: {dup[:5]}")
    out["parts"] = {name: len(p["labels"]) for name, p in parts.items()}
    return out


def category_strata(labels: list[dict]) -> dict:
    """Per investigated category: cases, should-not-verify (gold MODIFY or ESCALATED), clean should-verify."""
    out = {}
    for cat in ("PAYMENT_HISTORY", "ACCOUNT_STATUS", "BALANCE"):
        lab = [l for l in labels if cat in l["categories"] and l["gold"]["outcome"] != "DUPLICATE_IGNORED"]
        out[cat] = {"cases": len(lab),
                    "should_not_verify": sum(l["gold"]["outcome"] in ("MODIFY", "ESCALATED") for l in lab),
                    "should_verify": sum(l["gold"]["outcome"] == "VERIFIED_AS_REPORTED" for l in lab)}
    return out
