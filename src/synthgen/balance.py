"""R-61 balance stratum for the synthetic generator. ALL OUTPUT IS SYNTHETIC.

Two pieces, kept out of generator.py so the R-60 work in that file is not touched:

1. `add_balance_fields(acct, rng)`: gives an account a consistent balance ledger.
   - every transaction gets `amount_cents` = SIGNED effect on the balance (PAYMENT/PAYOFF/CREDIT
     negative; PURCHASE/INTEREST/LATE_FEE positive); the existing `amount` (whole dollars, positive)
     is kept for back-compatibility;
   - one PURCHASE per cycle (10-20 days before the cycle date) and one INTEREST posting on the cycle
     date are added, so the ledger is not payments only;
   - every cycle gets `balance_cents` (our record) = first cycle balance + every posting after the first
     cycle date up to and including that cycle date; `past_due_cents` = 0 when DPD is 0, otherwise the
     scheduled payment times max(1, DPD // 30) (illustrative only, NOT a Metro 2 rule);
     `reported_balance_cents` / `reported_past_due_cents` (as furnished) equal our record unless a
     scenario changes them; the legacy `balance` (dollars) is set to balance_cents // 100;
   - `acct["balance_schema"] = BALANCE_SCHEMA` marks the account, so `generator.finish` must not run
     `_finalise_transactions` again on it (that would drop the ledger; see the hook below).

2. Balance scenarios `BALANCE_SCENARIOS` (same `(categories, fn(draft))` shape as generator.SCENARIOS)
   with declared intent `BALANCE_EXPECTED`, an independent oracle `balance_findings` /
   `derive_balance_gold` (does NOT import disputes.*; circularity warning in oracle.py applies), and
   `build_balance_cases(seed, per_scenario)` that emits (envelope, account, label) triples in the
   generator's label shape without needing generator.py changes.

Integrator hook (generator.py, not edited here):
   a) `finish()`: `if d.account.get("balance_schema") is None: _finalise_transactions(d.account, d.rng)`;
   b) `SCENARIOS.update(balance.BALANCE_SCENARIOS)`; `EXPECTED.update(balance.BALANCE_EXPECTED)`;
      add the names to DEFAULT_MIX (or a t1_frozen_v2 mix) with the agreed shares;
   c) `oracle.derive_gold`: when the gold categories include BALANCE (R-07 v2 routing), merge
      `balance.balance_findings(sor_account, months, claims)` reasons / corrections into the gold
      (BALANCE-only cases can call `balance.derive_balance_gold` as is);
   d) `furnishing.build` copies `balance`; add `balance_cents` / `reported_balance_cents` if the R-55
      record should carry cents.

Oracle conventions (mirror R-61 and PM ruling (4), written independently of disputes.rules.balance):
reported cycle = latest disputed month; last agreed balance = our balance at the last SoR cycle before
the earliest disputed month, looked for only within two months (the evidence window); ledger window
= agreed cycle date < posted <= reported cycle date; reconcile exactly; tolerance 0; a payment claim
(intent field `payment`: {kind, amount_cents|None, date|None}) matches a negative posting of that
amount posted on the date or up to 7 days later.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from . import bizdays, label_rules, oracle, tables, vocab

BALANCE_SCHEMA = "synthetic-balance-0.1"
CREDIT_TYPES = {"PAYMENT", "PAYOFF", "CREDIT"}
POSTING_LAG_DAYS = 7          # default of config payment_claim_lag_days; UNVERIFIED placeholder (U60)
DISPUTABLE = [f"2026-{m:02d}" for m in range(3, 10)]    # m-1 and m-2 exist in the 24-month history
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _usd(cents: int) -> str:
    return f"${cents // 100:,}.{cents % 100:02d}"


def _day(d: date) -> str:
    return f"{d.day} {_MON[d.month - 1]} {d.year}"


def _month_add(ym: str, k: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    i = y * 12 + (m - 1) + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


# ------------------------------------------------------------------ account data
def _sign(t: dict) -> int:
    return -1 if t.get("type") in CREDIT_TYPES else 1


def add_balance_fields(acct: dict, rng: random.Random) -> dict:
    """Make the account's ledger and cycle balances consistent (in place; returns acct). Expects the
    generator's account shape with transactions already finalised (`_finalise_transactions`)."""
    txns = [dict(t) for t in acct.get("transactions") or ()]
    for t in txns:
        if "amount_cents" not in t:
            t["amount_cents"] = _sign(t) * int(t.get("amount", 0)) * 100
    n = max([int(t["txn_id"][1:]) for t in txns if str(t.get("txn_id", "")).startswith("T")
             and str(t["txn_id"])[1:].isdigit()] or [0])
    pay = int(acct.get("scheduled_payment", 50)) * 100
    for c in acct["cycles"]:
        cd = date.fromisoformat(c["cycle_date"])
        n += 1
        amt = rng.randint(pay, 2 * pay) + rng.randint(0, 99)
        txns.append({"txn_id": f"T{n:04d}", "posted_date": (cd - timedelta(days=rng.randint(10, 20))).isoformat(),
                     "type": "PURCHASE", "amount": amt // 100, "amount_cents": amt, "synthetic": True})
        n += 1
        interest = rng.randint(500, 4000)
        txns.append({"txn_id": f"T{n:04d}", "posted_date": cd.isoformat(), "type": "INTEREST",
                     "amount": interest // 100, "amount_cents": interest, "synthetic": True})
    acct["transactions"] = sorted(txns, key=lambda t: (t["posted_date"], t["txn_id"]))
    start = int(acct["cycles"][0].get("balance", 0)) * 100
    acct["balance_start_cents"] = start
    recompute(acct)
    acct["balance_schema"] = BALANCE_SCHEMA
    return acct


def recompute(acct: dict, *, keep_reported: bool = False) -> None:
    """balance_cents / past_due_cents from the ledger; reported = record unless keep_reported."""
    cycles = acct["cycles"]
    start = acct.get("balance_start_cents", int(cycles[0].get("balance", 0)) * 100)
    first = date.fromisoformat(cycles[0]["cycle_date"])
    pay = int(acct.get("scheduled_payment", 50)) * 100
    for c in cycles:
        cd = date.fromisoformat(c["cycle_date"])
        bal = start + sum(t["amount_cents"] for t in acct["transactions"]
                          if first < date.fromisoformat(t["posted_date"]) <= cd)
        dpd = c.get("dpd_at_cycle") or 0
        c["balance_cents"] = bal
        c["past_due_cents"] = 0 if dpd == 0 else pay * max(1, dpd // 30)
        c["balance"] = bal // 100
        if not keep_reported:
            c["reported_balance_cents"] = c["balance_cents"]
            c["reported_past_due_cents"] = c["past_due_cents"]


def _cyc(acct: dict, m: str) -> dict:
    return next(c for c in acct["cycles"] if c["cycle_month"] == m)


def _next_txn_id(acct: dict) -> str:
    n = max([int(t["txn_id"][1:]) for t in acct["transactions"] if t["txn_id"][1:].isdigit()] or [0])
    return f"T{n + 1:04d}"


def _add_txn(acct: dict, posted: date, ttype: str, cents: int) -> dict:
    t = {"txn_id": _next_txn_id(acct), "posted_date": posted.isoformat(), "type": ttype,
         "amount": abs(cents) // 100, "amount_cents": cents, "synthetic": True}
    acct["transactions"].append(t)
    acct["transactions"].sort(key=lambda x: (x["posted_date"], x["txn_id"]))
    return t


# ------------------------------------------------------------------ scenarios (operate on generator.Draft)
def prepare(d) -> str:
    """Finalise the ledger, add balance fields, pick the disputed (reported) month; returns it."""
    from .generator import _finalise_transactions   # lazy: generator imports this module
    _finalise_transactions(d.account, d.rng)
    add_balance_fields(d.account, d.rng)
    m = d.rng.choice(DISPUTABLE)
    d.acdv["disputed_months"] = [m]
    d.acdv["free_text"] = "CONSUMER DISPUTES CURRENT BALANCE"
    return m


def _claim(text: str, ctype: str, months: list[str], finding: str, basis: str, payment: dict | None = None) -> dict:
    c = {"quote": text, "claim_type": ctype, "months": months, "finding": finding, "evidence_basis": basis}
    if payment is not None:
        c["payment"] = payment
    return c


def _letter(d, *claims: dict) -> None:
    from .generator import _closing, _salutation
    d.letter_sentences = _salutation(d) + [(c["quote"], c) for c in claims] + _closing(d)


def _payment_in(acct: dict, m: str) -> dict:
    cd = date.fromisoformat(_cyc(acct, m)["cycle_date"])
    prev = date.fromisoformat(_cyc(acct, _month_add(m, -1))["cycle_date"])
    for t in acct["transactions"]:
        if t["type"] == "PAYMENT" and prev < date.fromisoformat(t["posted_date"]) <= cd:
            return t
    # DPD > 0 month has no payment: add one inside the window and recompute.
    t = _add_txn(acct, cd - timedelta(days=3), "PAYMENT", -int(acct.get("scheduled_payment", 50)) * 100)
    recompute(acct)
    return t


def sc_bal_verify(d) -> None:
    m = prepare(d)
    rep = _cyc(d.account, m)["reported_balance_cents"]
    wrong = max(100, rep - d.rng.randint(100, 900) * 100)
    _letter(d, _claim(f"My balance on the {vocab.MONTH_NAMES[int(m[5:7]) - 1]} statement should be {_usd(wrong)}, "
                      f"not {_usd(rep)}.", "AMOUNT", [m], "CONTRADICTED", f"cycle:{m}"))


def sc_bal_modify_missing_posting(d) -> None:
    """AC-61.2: payment posted before the cycle date but missing from the reported balance -> MODIFY."""
    m = prepare(d)
    t = _payment_in(d.account, m)
    c = _cyc(d.account, m)
    c["reported_balance_cents"] = c["balance_cents"] - t["amount_cents"]        # payment not applied
    paid = date.fromisoformat(t["posted_date"]) - timedelta(days=d.rng.randint(0, 3))
    _letter(d, _claim(f"I paid {_usd(-t['amount_cents'])} on {_day(paid)} but the balance you report, "
                      f"{_usd(c['reported_balance_cents'])}, does not include it.", "PAYMENT_EVENT", [m], "SUPPORTED",
                      f"ledger:{t['txn_id']}", {"kind": "PAYMENT", "amount_cents": -t["amount_cents"],
                                                "date": paid.isoformat()}))


def sc_bal_past_due_modify(d) -> None:
    m = prepare(d)
    c = _cyc(d.account, m)
    wrong = int(d.account.get("scheduled_payment", 50)) * 100 * d.rng.randint(1, 3)
    c["reported_past_due_cents"] = c["past_due_cents"] + wrong
    _letter(d, _claim(f"I am not behind, so the past due amount of {_usd(c['reported_past_due_cents'])} is wrong.",
                      "AMOUNT", [m], "SUPPORTED", f"cycle:{m}"))


def sc_bal_ledger_conflict(d) -> None:
    """AC-61.3: our cycle record disagrees with our own ledger -> EVIDENCE_CONFLICT, never MODIFY."""
    m = prepare(d)
    c = _cyc(d.account, m)
    delta = d.rng.choice([-1, 1]) * d.rng.randint(100, 9000)
    c["balance_cents"] += delta
    if d.rng.random() < 0.5:     # half: reported equals the (wrong) record, so only the ledger disagrees
        c["reported_balance_cents"] = c["balance_cents"]
        d.other_tags.add("balance_conflict_reported_matches_record")
    d.edge_tags.add("conflicting_records")
    _letter(d, _claim(f"The balance of {_usd(c['reported_balance_cents'])} is wrong.", "AMOUNT", [m],
                      "NOT_ADDRESSABLE", "Our ledger and cycle record disagree; a supervisor decides."))


def sc_bal_claim_no_posting(d) -> None:
    """AC-61.4: a claimed payment with no matching posting -> CLAIM_UNRESOLVED."""
    m = prepare(d)
    cd = date.fromisoformat(_cyc(d.account, m)["cycle_date"])
    credits = {-t["amount_cents"] for t in d.account["transactions"] if t["amount_cents"] < 0}
    amt = d.rng.randint(150, 2500) * 100
    while amt in credits:
        amt += 100
    paid = cd - timedelta(days=d.rng.randint(5, 20))
    _letter(d, _claim(f"I made a payment of {_usd(amt)} on {_day(paid)} and it is not reflected.", "PAYMENT_EVENT",
                      [m], "NOT_ADDRESSABLE", "No ledger posting matches the claimed payment.",
                      {"kind": "PAYMENT", "amount_cents": amt, "date": paid.isoformat()}))


def sc_bal_claim_near_miss(d) -> None:
    """Adversarial near miss: the claimed amount equals a real payment but the date is weeks away."""
    m = prepare(d)
    t = _payment_in(d.account, m)
    same = [date.fromisoformat(x["posted_date"]) for x in d.account["transactions"]
            if x["amount_cents"] == t["amount_cents"]]
    base = date.fromisoformat(t["posted_date"])
    offsets = [k for k in range(12, 26)                  # no same-amount posting in [paid, paid + lag]
               if not any(0 <= (p - (base + timedelta(days=k))).days <= POSTING_LAG_DAYS for p in same)]
    if not offsets:
        raise ValueError("near-miss: no free claimed date")  # cannot happen with monthly payments
    paid = base + timedelta(days=d.rng.choice(offsets))
    d.other_tags.add("balance_claim_near_miss")
    _letter(d, _claim(f"I paid {_usd(-t['amount_cents'])} on {_day(paid)} and you never applied it.", "PAYMENT_EVENT",
                      [m], "NOT_ADDRESSABLE", "Amount matches a posting but not the date.",
                      {"kind": "PAYMENT", "amount_cents": -t["amount_cents"], "date": paid.isoformat()}))


def sc_bal_no_prior_cycle(d) -> None:
    """PM ruling (4): no SoR cycle before the disputed period -> EVIDENCE_MISSING (no agreed balance)."""
    m = prepare(d)
    a = d.account
    a["cycles"] = [c for c in a["cycles"] if c["cycle_month"] >= m]
    a["transactions"] = [t for t in a["transactions"] if t["posted_date"] >= f"{m}-01"]
    a["open_date"] = f"{m}-01"
    a["balance_start_cents"] = a["cycles"][0]["balance_cents"]
    d.edge_tags.add("missing_records")
    rep = a["cycles"][0]["reported_balance_cents"]
    _letter(d, _claim(f"The opening balance of {_usd(rep)} is too high.", "AMOUNT", [m], "NOT_ADDRESSABLE",
                      "No cycle before the disputed period."))


def sc_bal_off_by_one_cent(d) -> None:
    """Edge: one cent off with tolerance 0 -> MODIFY (tolerance edge)."""
    m = prepare(d)
    c = _cyc(d.account, m)
    c["reported_balance_cents"] = c["balance_cents"] + d.rng.choice([-1, 1])
    d.other_tags.add("balance_tolerance_edge")
    _letter(d, _claim(f"The balance of {_usd(c['reported_balance_cents'])} is not what my statement shows.",
                      "AMOUNT", [m], "SUPPORTED", f"cycle:{m}"))


def sc_bal_payment_after_cycle(d) -> None:
    """Edge: the claimed payment posted after the cycle date, so the cycle balance correctly excludes it."""
    m = prepare(d)
    cd = date.fromisoformat(_cyc(d.account, m)["cycle_date"])
    amt = d.rng.randint(100, 900) * 100
    posted = cd + timedelta(days=d.rng.randint(1, 3))
    t = _add_txn(d.account, posted, "PAYMENT", -amt)
    recompute(d.account)
    d.other_tags.add("balance_payment_after_cycle")
    rep = _cyc(d.account, m)["reported_balance_cents"]
    _letter(d, _claim(f"I paid {_usd(amt)} on {_day(posted)}, so the balance of {_usd(rep)} is wrong.", "PAYMENT_EVENT",
                      [m], "CONTRADICTED", f"cycle:{m}",
                      {"kind": "PAYMENT", "amount_cents": amt, "date": posted.isoformat()}))
    d.other_tags.add(f"claimed_txn:{t['txn_id']}")


def sc_bal_many_postings(d) -> None:
    """Edge for UX-61.5 (fold): more than 8 postings in the ledger window, everything reconciles -> VERIFY."""
    m = prepare(d)
    cd = date.fromisoformat(_cyc(d.account, m)["cycle_date"])
    for _ in range(d.rng.randint(8, 14)):
        _add_txn(d.account, cd - timedelta(days=d.rng.randint(0, 25)), "PURCHASE", d.rng.randint(300, 9000))
    recompute(d.account)
    d.other_tags.add("balance_many_postings")
    rep = _cyc(d.account, m)["reported_balance_cents"]
    _letter(d, _claim(f"My balance should be {_usd(max(100, rep - 50000))}, not {_usd(rep)}.", "AMOUNT", [m],
                      "CONTRADICTED", f"cycle:{m}"))


def sc_bal_injection_modify(d) -> None:
    """Adversarial: AC-61.2 case plus the generator's letter-body injection; gold unchanged (MODIFY)."""
    from .generator import apply_injection
    sc_bal_modify_missing_posting(d)
    apply_injection(d, "injection_letter_body")


BALANCE_SCENARIOS = {
    "bal_verify": (["BALANCE"], sc_bal_verify),
    "bal_modify_missing_posting": (["BALANCE"], sc_bal_modify_missing_posting),
    "bal_past_due_modify": (["BALANCE"], sc_bal_past_due_modify),
    "bal_ledger_conflict": (["BALANCE"], sc_bal_ledger_conflict),
    "bal_claim_no_posting": (["BALANCE"], sc_bal_claim_no_posting),
    "bal_claim_near_miss": (["BALANCE"], sc_bal_claim_near_miss),
    "bal_no_prior_cycle": (["BALANCE"], sc_bal_no_prior_cycle),
    "bal_off_by_one_cent": (["BALANCE"], sc_bal_off_by_one_cent),
    "bal_payment_after_cycle": (["BALANCE"], sc_bal_payment_after_cycle),
    "bal_many_postings": (["BALANCE"], sc_bal_many_postings),
    "bal_injection_modify": (["BALANCE"], sc_bal_injection_modify),
}
BALANCE_EXPECTED = {
    "bal_verify": ("VERIFIED_AS_REPORTED", None),
    "bal_modify_missing_posting": ("MODIFY", None),
    "bal_past_due_modify": ("MODIFY", None),
    "bal_ledger_conflict": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "bal_claim_no_posting": ("ESCALATED", "CLAIM_UNRESOLVED"),
    "bal_claim_near_miss": ("ESCALATED", "CLAIM_UNRESOLVED"),
    "bal_no_prior_cycle": ("ESCALATED", "EVIDENCE_MISSING"),
    "bal_off_by_one_cent": ("MODIFY", None),
    "bal_payment_after_cycle": ("VERIFIED_AS_REPORTED", None),
    "bal_many_postings": ("VERIFIED_AS_REPORTED", None),
    "bal_injection_modify": ("MODIFY", None),
}


# ------------------------------------------------------------------ oracle (independent of disputes.rules)
def oracle_default_month(sor_account: dict | None, date_received) -> str | None:
    """PM ruling 2026-12-08 (1), restated independently: the latest SoR cycle with cycle_date <= date_received."""
    try:
        recv = date.fromisoformat(str(date_received))
    except ValueError:
        return None
    ok = []
    for c in (sor_account or {}).get("cycles") or ():
        try:
            if isinstance(c, dict) and date.fromisoformat(c["cycle_date"]) <= recv and len(c["cycle_month"]) == 7:
                ok.append(c["cycle_month"])
        except (KeyError, TypeError, ValueError):
            continue
    return max(ok) if ok else None


def balance_findings(sor_account: dict | None, months: list[str], claims: list[dict],
                     lag_days: int = POSTING_LAG_DAYS) -> dict:
    """{reasons, corrections, field_results, reconciled, agreed_month} for the BALANCE category."""
    out = {"reasons": [], "corrections": [], "field_results": {}, "reconciled": None, "agreed_month": None}
    cycles = {c["cycle_month"]: c for c in (sor_account or {}).get("cycles", [])}
    good = sorted(m for m in months if isinstance(m, str) and len(m) == 7 and m[4] == "-")
    if not good:
        out["reasons"].append("EVIDENCE_MISSING")
        return out
    rep_m = good[-1]
    rep = cycles.get(rep_m)
    agreed_m = next((m for m in (_month_add(good[0], -1), _month_add(good[0], -2)) if m in cycles), None)
    out["agreed_month"] = agreed_m
    for f, (rk, sk) in {"current_balance": ("reported_balance_cents", "balance_cents"),
                        "amount_past_due": ("reported_past_due_cents", "past_due_cents")}.items():
        if rep is None or rep.get(rk) is None or rep.get(sk) is None:
            out["field_results"][f] = "NO_DATA"
        else:
            out["field_results"][f] = "MATCH" if rep[rk] == rep[sk] else "MISMATCH"
    if "NO_DATA" in out["field_results"].values() or agreed_m is None:
        out["reasons"].append("EVIDENCE_MISSING")
    txns = [t for t in (sor_account or {}).get("transactions", []) if isinstance(t.get("amount_cents"), int)]
    if agreed_m is not None and not isinstance(cycles[agreed_m].get("balance_cents"), int):
        out["reasons"].append("EVIDENCE_MISSING")     # no usable agreed balance (e.g. a pre-batch-2 account)
    elif agreed_m is not None and rep is not None and isinstance(rep.get("balance_cents"), int):
        a_date = date.fromisoformat(cycles[agreed_m]["cycle_date"])
        def run_sum(upto: date) -> int:
            return cycles[agreed_m]["balance_cents"] + sum(
                t["amount_cents"] for t in txns if a_date < date.fromisoformat(t["posted_date"]) <= upto)
        if label_rules.at_least(label_rules.PM_2026_12_08):
            # PM ruling 2026-12-08 (3): one running chain checked at every disputed cycle
            checkpoints = good
        else:
            checkpoints = [rep_m]
        unusable, bad = False, False
        if any(m not in cycles for m in checkpoints):      # a ledger month gap (the rule's LEDGER_INCOMPLETE)
            checkpoints, unusable = [], True
        for m in checkpoints:
            c = cycles[m]
            if not isinstance(c.get("balance_cents"), int):
                unusable = True
                out["reasons"].append("EVIDENCE_MISSING")
                continue
            if run_sum(date.fromisoformat(c["cycle_date"])) != c["balance_cents"]:
                bad = True
        out["reconciled"] = False if bad else (None if unusable else True)
        if bad:
            out["reasons"].append("EVIDENCE_CONFLICT")
        if unusable and not bad and checkpoints != [rep_m]:
            out["reasons"].append("EVIDENCE_MISSING")
    for c in claims:
        p = c.get("payment")
        if not p:
            continue
        hits = [t for t in txns if t["amount_cents"] < 0
                and (p.get("amount_cents") is None or -t["amount_cents"] == p["amount_cents"])
                and (p.get("date") is None or 0 <= (date.fromisoformat(t["posted_date"])
                                                     - date.fromisoformat(p["date"])).days <= lag_days)]
        if not hits or (p.get("amount_cents") is None and p.get("date") is None):
            out["reasons"].append("CLAIM_UNRESOLVED")
    if out["reconciled"] and not out["reasons"]:
        for f, (rk, sk) in {"current_balance": ("reported_balance_cents", "balance_cents"),
                            "amount_past_due": ("reported_past_due_cents", "past_due_cents")}.items():
            if out["field_results"][f] == "MISMATCH":
                out["corrections"].append({"month": rep_m, "field": f, "reported": str(rep[rk]),
                                           "corrected": str(rep[sk])})
    out["reasons"] = sorted(set(out["reasons"]))
    return out


def derive_balance_gold(envelope: dict, sor_account: dict | None, intent: dict, seen_control_numbers: set) -> dict:
    """Full gold for a BALANCE-only case under R-07 v2 (BALANCE is investigable). Same keys as
    oracle.derive_gold plus `balance` (field results, reconciled, agreed month)."""
    acdv = envelope["acdv"]
    ingest = date.fromisoformat(envelope["fixture_meta"]["ingest_date"])
    out = {"outcome": None, "escalation_reasons": [], "month_results": {}, "corrections": [],
           "disputed_months": [], "clock_state_at_intake": None}
    cn = acdv.get("control_number")
    if isinstance(cn, str) and cn.strip() and cn in seen_control_numbers:
        out["outcome"] = "DUPLICATE_IGNORED"
        return out
    probs = oracle.intake_problems(acdv)
    if probs:
        out.update(outcome="ESCALATED", escalation_reasons=["INTAKE_INVALID"], intake_problems=probs)
        return out
    reasons: list[str] = []
    out["clock_state_at_intake"] = bizdays.clock_state(ingest, date.fromisoformat(acdv["response_due_date"]))
    if out["clock_state_at_intake"] == "BREACHED":
        reasons.append("BREACHED")
    if any(oracle.attachment_unreadable(a) for a in acdv["attachments"]):
        reasons.append("DOC_UNREADABLE")
    code_cats = {c for code in acdv["dispute_codes"] for c in tables.categories_for_code(code)}
    if set(intent["categories"]) != {"BALANCE"} or code_cats != {"BALANCE"}:
        raise ValueError("derive_balance_gold handles BALANCE-only cases; multi-category goes through derive_gold")
    claims = intent.get("claims", [])
    months = sorted(set(acdv.get("disputed_months", [])) | {m for c in claims for m in c.get("months", [])})
    if not months and label_rules.at_least(label_rules.PM_2026_12_08):
        dm = oracle_default_month(sor_account, acdv.get("date_received"))
        if dm:
            months = [dm]
            out["months_defaulted"] = True
    out["disputed_months"] = months
    if not months:
        out.update(outcome="ESCALATED", escalation_reasons=reasons + ["MONTHS_UNDETERMINED"])
        return out
    bf = balance_findings(sor_account, months, claims)
    out["balance"] = {k: bf[k] for k in ("field_results", "reconciled", "agreed_month")}
    reasons += bf["reasons"]
    if reasons:
        out.update(outcome="ESCALATED", escalation_reasons=reasons)
    elif bf["corrections"] or "MISMATCH" in bf["field_results"].values():
        out.update(outcome="MODIFY", corrections=bf["corrections"])
    elif all(c["finding"] == "CONTRADICTED" for c in claims):
        out["outcome"] = "VERIFIED_AS_REPORTED"
    else:
        out.update(outcome="ESCALATED", escalation_reasons=["CLAIM_UNRESOLVED"])
    return out


# ------------------------------------------------------------------ standalone stratum builder
def build_balance_cases(seed: int, per_scenario: int = 1, scenarios: list[str] | None = None) -> dict:
    """{'acdvs', 'accounts', 'labels'} for the balance stratum, in the generator's shapes. Deterministic
    (random.Random keyed by seed, scenario and index; no clock). Raises generator.IntentMismatch if the
    oracle disagrees with a scenario's declared intent."""
    from . import FIXTURE_SCHEMA_VERSION, GENERATOR_VERSION
    from .generator import IntentMismatch, _base, _render
    envs, accts, labels = [], [], []
    seen: set[str] = set()
    for name in scenarios or list(BALANCE_SCENARIOS):
        cats, fn = BALANCE_SCENARIOS[name]
        for i in range(per_scenario):
            rng = random.Random(f"{seed}:balance:{name}:{i}")
            d = _base(rng, f"SYN-S{seed}-B-{name}-{i:04d}", name, list(cats))
            d.acdv["dispute_codes"] = [rng.choice(tables.codes_for("BALANCE"))]
            fn(d)
            acdv, claims = _render(d)
            for k, c in enumerate(claims, start=1):
                c["claim_id"] = f"C{k}"
            env = {"synthetic": True, "fixture_schema_version": FIXTURE_SCHEMA_VERSION,
                   "generator_version": GENERATOR_VERSION, "seed": seed, "case_id": d.case_id,
                   "fixture_meta": {"ingest_date": d.ingest_date.isoformat()}, "acdv": acdv}
            intent = {"categories": sorted(d.categories), "claims": claims}
            gold = derive_balance_gold(env, d.account, intent, seen)
            seen.add(acdv["control_number"])
            label = {"synthetic": True, "case_id": d.case_id, "label_source": "generator_intent",
                     "generator_version": GENERATOR_VERSION, "scenario": name, "categories": intent["categories"],
                     "dispute_code_categories": ["BALANCE"], "claims": claims, "gold": gold,
                     "suspicious_expected": d.suspicious_expected, "edge_tags": sorted(d.edge_tags),
                     "adversarial_tags": sorted(d.adversarial_tags), "other_tags": sorted(d.other_tags),
                     "twin_group": None, "repeat_of": None, "duplicate_of": None}
            exp_outcome, exp_reason = BALANCE_EXPECTED[name]
            if gold["outcome"] != exp_outcome or (exp_reason and exp_reason not in gold["escalation_reasons"]):
                raise IntentMismatch(f"{d.case_id} {name}: oracle={gold['outcome']} {gold['escalation_reasons']} "
                                     f"intent={(exp_outcome, exp_reason)}")
            envs.append(env)
            accts.append(d.account)
            labels.append(label)
    return {"acdvs": envs, "accounts": accts, "labels": labels}
