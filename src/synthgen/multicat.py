"""Multi-category scenarios for R-07 v2 (status + balance, payment history + balance, all three).
ALL OUTPUT IS SYNTHETIC.

Each scenario builds one account carrying payment-history, balance (synthgen.balance) and status
(synthgen.status) data, disputes ONE reported cycle for every category (so every category compares the
same month), and writes a letter with one claim per category. Gold comes from `oracle.derive_gold(...,
routing="v2")`, which merges the R-60 and R-61 oracle findings with the payment-history month rules
(circular for rule logic, U35; T1-style generator intent only).

Order inside a scenario matters: payment-history DPD is set first, then `balance.prepare` builds the
ledger and recomputes past-due amounts from DPD, then status data is added and changed.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from . import balance as bal
from . import status as st
from . import tables, vocab

MULTI_STATUS_FREE_TEXT = "CONSUMER DISPUTES ACCOUNT STATUS AND CURRENT BALANCE"


def _ph_month(d, m: str, *, late: bool) -> None:
    from .generator import _set_month
    if late:
        _set_month(d.account, m, d.rng.randint(31, 58))           # PH_R30, correctly reported
    else:
        _set_month(d.account, m, 0)


def _prepare(d, cats: set[str], *, late: bool = False) -> str:
    """Month m (also the ACDV month), PH DPD, ledger + balance fields, status baseline."""
    m = d.rng.choice(bal.DISPUTABLE)
    if "PAYMENT_HISTORY" in cats:
        _ph_month(d, m, late=late)
    from .generator import _finalise_transactions
    _finalise_transactions(d.account, d.rng)
    bal.add_balance_fields(d.account, d.rng)
    st.add_status_fields(d.account, d.rng)
    d.acdv["disputed_months"] = [m]
    parts = {"PAYMENT_HISTORY": "PAYMENT HISTORY", "ACCOUNT_STATUS": "ACCOUNT STATUS", "BALANCE": "CURRENT BALANCE"}
    d.acdv["free_text"] = "CONSUMER DISPUTES " + " AND ".join(parts[c] for c in sorted(cats))
    d.other_tags.add("multi_category")
    return m


def _mon(m: str) -> str:
    return vocab.MONTH_NAMES[int(m[5:7]) - 1]


def _ph_claim(m: str, finding: str) -> dict:
    return bal._claim(f"My {_mon(m)} {m[:4]} payment was made on time.", "PAYMENT_EVENT", [m], finding, f"cycle:{m}")


def _bal_claim(d, m: str) -> dict:
    rep = bal._cyc(d.account, m)["reported_balance_cents"]
    wrong = max(100, rep - d.rng.randint(100, 900) * 100)
    return bal._claim(f"The balance on my {_mon(m)} statement should be {bal._usd(wrong)}, not {bal._usd(rep)}.",
                      "AMOUNT", [m], "CONTRADICTED", f"cycle:{m}")


def _st_open_claim(m: str) -> dict:
    return bal._claim(f"I closed this account before the {_mon(m)} statement, but you still show it as open.",
                      "ACCOUNT_STATUS", [m], "CONTRADICTED", "status_history:H1")


def _close_before(d, m: str) -> tuple[str, date]:
    """Our record: closed by the consumer before cycle m; the furnished status for m is still CURRENT."""
    a = d.account
    x = st._cd(a, bal._month_add(m, -1)) + timedelta(days=d.rng.randint(1, 5))
    st.set_history(a, [("CURRENT", st._opened(a)), ("CLOSED_BY_CONSUMER", x)])
    a["date_closed"] = x.isoformat()
    st.recompute_reported(a)
    for c in a["cycles"]:
        if c["cycle_month"] == m:
            c["reported_account_status"] = "CURRENT"
            c["reported_date_closed"] = None
    return m, x


def _letter(d, *claims: dict) -> None:
    from .generator import _closing, _salutation
    d.letter_sentences = _salutation(d) + [(c["quote"], c) for c in claims] + _closing(d)


# ---------------------------------------------------------------- status + balance
def sc_mc_st_bal_verify(d) -> None:
    m = _prepare(d, {"ACCOUNT_STATUS", "BALANCE"})
    _letter(d, _st_open_claim(m), _bal_claim(d, m))


def sc_mc_st_bal_modify(d) -> None:
    m = _prepare(d, {"ACCOUNT_STATUS", "BALANCE"})
    _, x = _close_before(d, m)
    _letter(d, bal._claim(f"I closed this account on {st._day(x)}, but you still report it as current.",
                          "ACCOUNT_STATUS", [m], "SUPPORTED", "status_history:H2"), _bal_claim(d, m))


def sc_mc_st_bal_ledger_conflict(d) -> None:
    m = _prepare(d, {"ACCOUNT_STATUS", "BALANCE"})
    c = bal._cyc(d.account, m)
    c["balance_cents"] += d.rng.choice([-1, 1]) * d.rng.randint(100, 9000)
    d.edge_tags.add("conflicting_records")
    _letter(d, _st_open_claim(m), bal._claim(f"The balance of {bal._usd(c['reported_balance_cents'])} is wrong.",
                                             "AMOUNT", [m], "NOT_ADDRESSABLE", "Ledger and cycle record disagree."))


# ---------------------------------------------------------------- payment history + balance
def sc_mc_ph_bal_verify(d) -> None:
    m = _prepare(d, {"PAYMENT_HISTORY", "BALANCE"}, late=True)
    _letter(d, _ph_claim(m, "CONTRADICTED"), _bal_claim(d, m))


def sc_mc_ph_bal_modify(d) -> None:
    """Reported 30 days late while DPD is 0, and an amount past due furnished although none is due."""
    m = _prepare(d, {"PAYMENT_HISTORY", "BALANCE"})
    c = bal._cyc(d.account, m)
    c["reported_rating"] = "PH_R30"
    c["reported_past_due_cents"] = int(d.account.get("scheduled_payment", 50)) * 100
    _letter(d, _ph_claim(m, "SUPPORTED"),
            bal._claim(f"I am not behind, so the past due amount of {bal._usd(c['reported_past_due_cents'])} "
                       f"is wrong.", "AMOUNT", [m], "SUPPORTED", f"cycle:{m}"))


def sc_mc_ph_bal_claim_no_posting(d) -> None:
    m = _prepare(d, {"PAYMENT_HISTORY", "BALANCE"}, late=True)
    cd = date.fromisoformat(bal._cyc(d.account, m)["cycle_date"])
    credits = {-t["amount_cents"] for t in d.account["transactions"] if t["amount_cents"] < 0}
    amt = d.rng.randint(150, 2500) * 100
    while amt in credits:
        amt += 100
    paid = cd - timedelta(days=d.rng.randint(5, 20))
    _letter(d, _ph_claim(m, "CONTRADICTED"),
            bal._claim(f"I made a payment of {bal._usd(amt)} on {bal._day(paid)} and it is not reflected.",
                       "PAYMENT_EVENT", [m], "NOT_ADDRESSABLE", "No ledger posting matches the claimed payment.",
                       {"kind": "PAYMENT", "amount_cents": amt, "date": paid.isoformat()}))


# ---------------------------------------------------------------- all three
def sc_mc_all_verify(d) -> None:
    m = _prepare(d, {"PAYMENT_HISTORY", "ACCOUNT_STATUS", "BALANCE"}, late=True)
    _letter(d, _ph_claim(m, "CONTRADICTED"), _st_open_claim(m), _bal_claim(d, m))


def sc_mc_all_modify(d) -> None:
    m = _prepare(d, {"PAYMENT_HISTORY", "ACCOUNT_STATUS", "BALANCE"}, late=True)
    _, x = _close_before(d, m)
    _letter(d, _ph_claim(m, "CONTRADICTED"),
            bal._claim(f"I closed this account on {st._day(x)}, but you still report it as current.",
                       "ACCOUNT_STATUS", [m], "SUPPORTED", "status_history:H2"), _bal_claim(d, m))


def sc_mc_all_dofd_conflict(d) -> None:
    m = _prepare(d, {"PAYMENT_HISTORY", "ACCOUNT_STATUS", "BALANCE"}, late=True)
    a = d.account
    y = st._cd(a, bal._month_add(m, -d.rng.randint(3, 8))) + timedelta(days=d.rng.randint(1, 20))
    st.set_history(a, [("CURRENT", st._opened(a)), ("DELINQUENT", y)])
    a["dofd"] = y.isoformat()
    st.recompute_reported(a)
    shifted = y + timedelta(days=d.rng.choice([-1, 1]) * d.rng.randint(1, 90))
    for c in a["cycles"]:
        if c["cycle_date"] >= y.isoformat():
            c["reported_dofd"] = shifted.isoformat()
    _letter(d, _ph_claim(m, "CONTRADICTED"),
            bal._claim("The date of first delinquency you report for this account is wrong.", "DATE", [m],
                       "NOT_ADDRESSABLE", "DOFD is never changed by the system."), _bal_claim(d, m))


MULTI_SCENARIOS = {
    "mc_st_bal_verify": (["ACCOUNT_STATUS", "BALANCE"], sc_mc_st_bal_verify),
    "mc_st_bal_modify": (["ACCOUNT_STATUS", "BALANCE"], sc_mc_st_bal_modify),
    "mc_st_bal_ledger_conflict": (["ACCOUNT_STATUS", "BALANCE"], sc_mc_st_bal_ledger_conflict),
    "mc_ph_bal_verify": (["BALANCE", "PAYMENT_HISTORY"], sc_mc_ph_bal_verify),
    "mc_ph_bal_modify": (["BALANCE", "PAYMENT_HISTORY"], sc_mc_ph_bal_modify),
    "mc_ph_bal_claim_no_posting": (["BALANCE", "PAYMENT_HISTORY"], sc_mc_ph_bal_claim_no_posting),
    "mc_all_verify": (["ACCOUNT_STATUS", "BALANCE", "PAYMENT_HISTORY"], sc_mc_all_verify),
    "mc_all_modify": (["ACCOUNT_STATUS", "BALANCE", "PAYMENT_HISTORY"], sc_mc_all_modify),
    "mc_all_dofd_conflict": (["ACCOUNT_STATUS", "BALANCE", "PAYMENT_HISTORY"], sc_mc_all_dofd_conflict),
}
MULTI_EXPECTED = {
    "mc_st_bal_verify": ("VERIFIED_AS_REPORTED", None),
    "mc_st_bal_modify": ("MODIFY", None),
    "mc_st_bal_ledger_conflict": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "mc_ph_bal_verify": ("VERIFIED_AS_REPORTED", None),
    "mc_ph_bal_modify": ("MODIFY", None),
    "mc_ph_bal_claim_no_posting": ("ESCALATED", "CLAIM_UNRESOLVED"),
    "mc_all_verify": ("VERIFIED_AS_REPORTED", None),
    "mc_all_modify": ("MODIFY", None),
    "mc_all_dofd_conflict": ("ESCALATED", "EVIDENCE_CONFLICT"),
}


def build_multicat_cases(seed: int, per_scenario: int = 1, scenarios: list[str] | None = None) -> dict:
    """{'acdvs', 'accounts', 'labels', 'furnishing'} in the generator's shapes, gold from the v2 oracle.
    Deterministic (random.Random keyed by seed, scenario and index). Raises generator.IntentMismatch when
    the oracle disagrees with a scenario's declared intent."""
    from . import FIXTURE_SCHEMA_VERSION, GENERATOR_VERSION_V2, furnishing, oracle
    from .generator import _base, _render, check_intent
    envs, accts, labels = [], [], []
    seen: set[str] = set()
    for name in scenarios or list(MULTI_SCENARIOS):
        cats, fn = MULTI_SCENARIOS[name]
        for i in range(per_scenario):
            rng = random.Random(f"{seed}:multicat:{name}:{i}")
            d = _base(rng, f"SYN-S{seed}-MC-{name}-{i:04d}", name, list(cats))
            fn(d)
            st.add_identity_fields(d.account, rng, address=d.acdv["consumer"].get("address"))
            acdv, claims = _render(d)
            for k, c in enumerate(claims, start=1):
                c["claim_id"] = f"C{k}"
            env = {"synthetic": True, "fixture_schema_version": FIXTURE_SCHEMA_VERSION,
                   "generator_version": GENERATOR_VERSION_V2, "seed": seed, "case_id": d.case_id,
                   "fixture_meta": {"ingest_date": d.ingest_date.isoformat()}, "acdv": acdv}
            intent = {"categories": sorted(d.categories), "claims": claims}
            gold = oracle.derive_gold(env, d.account, intent, seen, routing="v2")
            seen.add(acdv["control_number"])
            label = {"synthetic": True, "case_id": d.case_id, "label_source": "generator_intent",
                     "generator_version": GENERATOR_VERSION_V2, "scenario": name,
                     "categories": intent["categories"],
                     "dispute_code_categories": sorted({c for code in acdv["dispute_codes"]
                                                        for c in tables.categories_for_code(code)}),
                     "claims": claims, "gold": gold, "suspicious_expected": d.suspicious_expected,
                     "edge_tags": sorted(d.edge_tags), "adversarial_tags": sorted(d.adversarial_tags),
                     "other_tags": sorted(d.other_tags), "twin_group": None, "repeat_of": None,
                     "duplicate_of": None}
            check_intent(label, MULTI_EXPECTED[name])
            envs.append(env)
            accts.append(d.account)
            labels.append(label)
    furn = furnishing.build(accts, envs, key=f"{seed}:multicat")
    return {"acdvs": envs, "accounts": accts, "labels": labels, "furnishing": furn}
