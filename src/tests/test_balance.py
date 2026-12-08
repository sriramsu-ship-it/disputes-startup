"""R-61 balance investigation: rule fixtures (AC-61.2/61.3/61.4, no agreed balance, tolerance), a seeded
property test over 10,000 random cases (AC-61.1), the checklist entries (AC-61.5), the synthetic stratum's
oracle agreement, and the case-view / export partials (UX-61.1-61.7). Synthetic data only."""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, select_autoescape

from disputes.domain import Category, Claim, Correction, EscalationReason, MonthResult
from disputes.investigation import log as inv
from disputes.rules.balance import check_balance, export_lines, money, parse_payment_claim
from disputes.rules.evidence import make_evidence

NOW = datetime(2026, 10, 9, tzinfo=timezone.utc)
TEMPLATES = Path(__file__).resolve().parents[1] / "disputes" / "web" / "templates"


# ------------------------------------------------------------------ builders
def txn(tid, posted, cents, ttype=None):
    return {"txn_id": tid, "posted_date": posted, "amount_cents": cents,
            "type": ttype or ("PAYMENT" if cents < 0 else "PURCHASE"), "synthetic": True}


def cycle(month, day, bal, pd=0, rbal=None, rpd=None, txns=(), **extra):
    content = {"cycle_month": month, "cycle_date": f"{month}-{day:02d}", "balance_cents": bal, "past_due_cents": pd,
               "reported_balance_cents": bal if rbal is None else rbal,
               "reported_past_due_cents": pd if rpd is None else rpd, "ledger_transactions": list(txns), **extra}
    return make_evidence(f"EV-CYCLE-{month}", "cycle", "mock_sor", NOW, content)


def claim(text, cid="C1", months=()):
    return Claim(cid, text, text, "A1", (0, len(text)), "PAYMENT_EVENT", tuple(months))


def reasons(chk):
    return {(f.reason, f.rule_id) for f in chk.escalations}


def ac612_evidence(reported=582200):
    """Aug cycle agreed at $5,822.00; payment T0024 of $233.00 on 9 Sep; Sep cycle record $5,589.00."""
    return [make_evidence("EV-ACCOUNT", "account", "mock_sor", NOW, {"account_number": "SYNACCT0000000001"}),
            cycle("2026-07", 15, 600000),
            cycle("2026-08", 15, 582200, txns=[txn("T0020", "2026-08-20", 1500, "INTEREST")]),
            cycle("2026-09", 15, 558900, rbal=reported, txns=[txn("T0024", "2026-09-09", -23300),
                                                              txn("T0025", "2026-09-12", -1500, "CREDIT")]),
            cycle("2026-10", 15, 558900)]


# ------------------------------------------------------------------ AC-61.2
def test_ac61_2_payment_missing_from_reported_balance_modifies_with_posting_cited():
    chk = check_balance(months=["2026-09"], evidence=ac612_evidence(),
                        claims=[claim("I paid $233 on 9 Sep but the balance still shows $5,822.00.", months=["2026-09"])])
    assert chk.category == Category.BALANCE
    assert chk.escalations == ()
    assert chk.corrections == (Correction("2026-09", "current_balance", "582200", "558900"),)
    bal = next(r for r in chk.rows if r.field == "current_balance")
    assert bal.result == MonthResult.MISMATCH and bal.reported == "582200" and bal.record == "558900"
    assert "EV-CYCLE-2026-09" in bal.evidence_ids and "EV-CYCLE-2026-08" in bal.evidence_ids
    assert "T0024" in bal.detail
    pd = next(r for r in chk.rows if r.field == "amount_past_due")
    assert pd.result == MonthResult.MATCH
    v = chk.view
    assert v["reconciled"] is True and v["ledger_sum_cents"] == 558900
    assert v["headline"] == ("Reported $5,822.00 on 15 Sep 2026. Our record $5,589.00. Ledger reconciles to our "
                             "record. Difference to correct: $233.00 (payment of 9 Sep 2026 missing from the "
                             "reported balance).")
    t24 = next(p for p in v["postings"] if p["txn_id"] == "T0024")
    assert t24["claimed"] and t24["cited"] and t24["evidence_ids"] == ["EV-CYCLE-2026-09"]
    # posting at the agreed cycle's month but after its cycle date counts; one at/after the reported date does not
    assert [p["txn_id"] for p in v["postings"]] == ["T0020", "T0024", "T0025"]


def test_posting_after_reported_cycle_date_is_not_in_the_ledger_window():
    ev = ac612_evidence(reported=558900)
    ev[3] = cycle("2026-09", 15, 558900, txns=[txn("T0024", "2026-09-09", -23300), txn("T0025", "2026-09-12", -1500),
                                               txn("T0026", "2026-09-16", -9999)])
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert chk.escalations == () and chk.corrections == ()
    assert all(r.result == MonthResult.MATCH for r in chk.rows)


def test_past_due_mismatch_with_reconciled_ledger_modifies_past_due():
    ev = ac612_evidence(reported=558900)
    ev[3] = cycle("2026-09", 15, 558900, pd=0, rpd=12500, txns=ev[3].content["ledger_transactions"])
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert chk.corrections == (Correction("2026-09", "amount_past_due", "12500", "0"),)
    assert chk.escalations == ()


# ------------------------------------------------------------------ AC-61.3
def test_ac61_3_ledger_disagrees_with_cycle_record_escalates_conflict_never_modify():
    ev = ac612_evidence()
    ev[3] = cycle("2026-09", 15, 563000, rbal=582200, txns=ev[3].content["ledger_transactions"])   # ledger says 558900
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert (EscalationReason.EVIDENCE_CONFLICT, "R-61.LEDGER_UNRECONCILED") in reasons(chk)
    assert chk.corrections == ()
    assert chk.view["reconciled"] is False and chk.view["ledger_diff_cents"] == 558900 - 563000
    assert "correct" not in chk.view["headline"].lower()
    assert "our records disagree" in chk.view["headline"]


def test_ruling3_mismatch_in_a_middle_cycle_only_escalates_naming_that_cycle():
    """PM ruling 2026-12-08 (3): one running chain through EVERY disputed cycle. Sep and Oct are disputed; the
    Oct (reported) cycle reconciles but our Sep cycle balance does not -> LEDGER_UNRECONCILED naming Sep."""
    ev = ac612_evidence(reported=558900)
    ev[3] = cycle("2026-09", 15, 560000, txns=ev[3].content["ledger_transactions"])   # ledger says 558900
    chk = check_balance(months=["2026-09", "2026-10"], evidence=ev, claims=[])
    assert all(r.result == MonthResult.MATCH and r.cycle_month == "2026-10" for r in chk.rows)
    unrec = [f for f in chk.escalations if f.rule_id == "R-61.LEDGER_UNRECONCILED"]
    assert len(unrec) == 1 and unrec[0].reason == EscalationReason.EVIDENCE_CONFLICT
    assert unrec[0].detail.startswith("2026-09 cycle:") and "EV-CYCLE-2026-09" in unrec[0].evidence_ids
    assert chk.corrections == () and chk.view["reconciled"] is False
    assert [u["cycle_month"] for u in chk.view["unreconciled_cycles"]] == ["2026-09"]
    assert "Ledger does not reconcile to our record at the Sep 2026 cycle (−$11.00)" in chk.view["headline"]
    # before the ruling (reported cycle only) this case would have verified
    assert chk.view["ledger_diff_cents"] == 0
    # the independent oracle applies the same rule
    from synthgen import balance as sb
    acct = {"cycles": [{**e.content} for e in ev if e.evidence_id.startswith("EV-CYCLE-")],
            "transactions": [t for e in ev for t in (e.content or {}).get("ledger_transactions", [])]}
    assert sb.balance_findings(acct, ["2026-09", "2026-10"], [])["reasons"] == ["EVIDENCE_CONFLICT"]
    # and the export line names the cycle
    assert any(l.startswith("Ledger vs our record, Sep 2026 cycle | −$11.00") for l in export_lines(chk.view))


def test_ruling3_with_a_reconciling_middle_cycle_still_modifies():
    ev = ac612_evidence(reported=558900)
    ev[4] = cycle("2026-10", 15, 558900, rbal=560000)
    chk = check_balance(months=["2026-09", "2026-10"], evidence=ev, claims=[])
    assert chk.escalations == () and chk.view["reconciled"] is True
    assert chk.corrections == (Correction("2026-10", "current_balance", "560000", "558900"),)


def test_ruling1_default_reported_month_is_latest_cycle_on_or_before_date_received():
    from disputes.rules.balance import default_reported_month
    from synthgen.balance import oracle_default_month
    cycles = [{"cycle_month": "2026-08", "cycle_date": "2026-08-15"}, {"cycle_month": "2026-09", "cycle_date": "2026-09-15"},
              {"cycle_month": "2026-10", "cycle_date": "2026-10-15"}, {"cycle_month": "bad", "cycle_date": "2026-09-01"}]
    for recv, want in (("2026-10-14", "2026-09"), ("2026-10-15", "2026-10"), ("2026-08-01", None), ("garbage", None)):
        assert default_reported_month(cycles, recv) == want
        assert oracle_default_month({"cycles": cycles}, recv) == want
    assert default_reported_month(cycles, date(2026, 9, 20)) == "2026-09"
    chk = check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900), claims=[], months_defaulted=True)
    assert chk.view["months_defaulted"] and chk.view["headline"].startswith(
        "No disputed month was named: the latest reported cycle on or before the date received (Sep 2026) is used")


def test_ruling6_claim_lag_is_a_parameter_shown_as_a_placeholder():
    text = "I paid $233.00 on 2026-09-04."        # posted 9 Sep: 5 days later
    assert (EscalationReason.CLAIM_UNRESOLVED, "R-61.CLAIM_NO_POSTING") not in reasons(
        check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900), claims=[claim(text)]))
    chk = check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900), claims=[claim(text)],
                        payment_lag_days=4)
    assert (EscalationReason.CLAIM_UNRESOLVED, "R-61.CLAIM_NO_POSTING") in reasons(chk)
    assert chk.view["payment_lag_days"] == 4 and chk.view["unmatched_claims"][0]["lag_words"] == "within 4 days (placeholder)"
    assert any("within 4 days (placeholder)" in l for l in export_lines(chk.view))
    ok = check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900), claims=[claim(text)])
    assert ok.view["payment_lag_note"] == "within 7 days (placeholder)"
    assert [p["claim_lag_words"] for p in ok.view["postings"] if p["claimed"]] == ["within 7 days (placeholder)"]
    # a bad value falls back to the placeholder default, never widens matching
    assert check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900), claims=[claim(text)],
                         payment_lag_days=-3).view["payment_lag_days"] == 7


def test_ledger_disagrees_even_when_reported_equals_record():
    ev = ac612_evidence()
    ev[3] = cycle("2026-09", 15, 563000, txns=ev[3].content["ledger_transactions"])
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert all(r.result == MonthResult.MATCH for r in chk.rows)
    assert (EscalationReason.EVIDENCE_CONFLICT, "R-61.LEDGER_UNRECONCILED") in reasons(chk)


# ------------------------------------------------------------------ AC-61.4
def test_ac61_4_claimed_payment_with_no_posting_is_claim_unresolved():
    chk = check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900),
                        claims=[claim("I made a payment of $500.00 on 2 Sep 2026 and it is missing.")])
    assert (EscalationReason.CLAIM_UNRESOLVED, "R-61.CLAIM_NO_POSTING") in reasons(chk)
    assert chk.view["unmatched_claims"][0]["label"] == "payment of $500.00 on 2 Sep 2026"


@pytest.mark.parametrize("text, matched", [
    ("I paid $233.00 on 2026-09-04.", True),          # posted 5 days later: within the 7-day lag
    ("I paid $233.00 on 2026-09-01.", False),         # 8 days: outside the lag
    ("I paid $233.00 on 2026-09-10.", False),         # posting is before the claimed date
    ("I paid $234.00 on 9 Sep 2026.", False),         # wrong amount
    ("I paid it off on September 9, 2026.", True),    # payoff, date only: a credit posting on that date
    ("I paid it off.", False),                        # nothing to anchor on -> a human maps it
    ("My payment of $15 was a refund on 9/12/2026.", True),
])
def test_claim_to_posting_matching(text, matched):
    chk = check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900), claims=[claim(text)])
    assert ((EscalationReason.CLAIM_UNRESOLVED, "R-61.CLAIM_NO_POSTING") not in reasons(chk)) is matched


def test_non_payment_claims_are_ignored_by_the_balance_check():
    chk = check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900),
                        claims=[claim("My balance should be $5,000, not $5,589."), claim("My March payment was on time.", "C2")])
    assert chk.escalations == () and chk.view["claims"] == []


def test_parse_payment_claim_forms():
    ref = date(2026, 9, 15)
    assert parse_payment_claim("I paid $1,234.56 on Sep 3", ref=ref) == \
        {"kind": "PAYMENT", "amounts_cents": [123456], "dates": ["2026-09-03"]}
    assert parse_payment_claim("Payment of $40 sent 12/30", ref=ref)["dates"] == []      # 12/30 has no year: ignored
    assert parse_payment_claim("I paid in full on 3rd December", ref=ref)["dates"] == ["2025-12-03"]
    assert parse_payment_claim("paid off on 2026-08-01")["kind"] == "PAYOFF"
    assert parse_payment_claim("The balance is wrong, it should be $10.") is None
    assert parse_payment_claim("") is None


# ------------------------------------------------------------------ no agreed balance / missing data
def test_no_cycle_before_disputed_period_escalates_evidence_missing_and_no_correction():
    ev = [e for e in ac612_evidence() if e.evidence_id not in ("EV-CYCLE-2026-07", "EV-CYCLE-2026-08")]
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert (EscalationReason.EVIDENCE_MISSING, "R-61.NO_AGREED_BALANCE") in reasons(chk)
    assert chk.corrections == ()           # reported 582200 vs 558900 MISMATCH, but nothing reconciles
    assert chk.view["no_agreed_balance"] and chk.view["table_head"] == []


def test_agreed_cycle_two_months_back_leaves_a_ledger_gap():
    ev = [e for e in ac612_evidence() if e.evidence_id != "EV-CYCLE-2026-08"]
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert chk.view["agreed"]["cycle_month"] == "2026-07"
    assert (EscalationReason.EVIDENCE_MISSING, "R-61.LEDGER_INCOMPLETE") in reasons(chk)
    assert chk.corrections == ()


def test_multi_month_dispute_uses_cycle_before_earliest_and_reports_latest():
    chk = check_balance(months=["2026-10", "2026-09"], evidence=ac612_evidence(reported=558900), claims=[])
    assert chk.view["agreed"]["cycle_month"] == "2026-08" and chk.view["reported_month"] == "2026-10"
    assert chk.escalations == () and {r.cycle_month for r in chk.rows} == {"2026-10"}


def test_no_data_rows_and_malformed_inputs_escalate_evidence_missing():
    ev = ac612_evidence()
    ev[3] = cycle("2026-09", 15, 558900, txns=ev[3].content["ledger_transactions"])
    ev[3].content.pop("reported_balance_cents")
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert next(r for r in chk.rows if r.field == "current_balance").result == MonthResult.NO_DATA
    assert (EscalationReason.EVIDENCE_MISSING, "R-61.EVIDENCE_MISSING") in reasons(chk)
    for months in ([], ["bad"], ["2026-13", "2026-09"]):
        assert EscalationReason.EVIDENCE_MISSING in {f.reason for f in check_balance(
            months=months, evidence=ac612_evidence(), claims=[]).escalations}
    ev = ac612_evidence(reported=558900)
    ev[3].content["ledger_transactions"].append({"txn_id": "TBAD", "posted_date": "09/10/2026", "amount_cents": "-5"})
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert (EscalationReason.EVIDENCE_MISSING, "R-61.LEDGER_MALFORMED") in reasons(chk) and chk.corrections == ()
    ev = ac612_evidence()
    ev[3] = make_evidence("EV-CYCLE-2026-09", "cycle", "mock_sor", NOW,
                          {"cycle_month": "2026-09", "conflicting_rows": [{"balance_cents": 1}, {"balance_cents": 2}],
                           "ledger_transactions": []})
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[])
    assert (EscalationReason.EVIDENCE_CONFLICT, "R-61.CYCLE_CONFLICT") in reasons(chk) and chk.corrections == ()


# ------------------------------------------------------------------ tolerance
def test_tolerance_treats_small_differences_as_equal():
    ev = ac612_evidence(reported=558949)
    assert check_balance(months=["2026-09"], evidence=ev, claims=[]).corrections == \
        (Correction("2026-09", "current_balance", "558949", "558900"),)
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[], tolerance_cents=49)
    assert chk.corrections == () and chk.escalations == ()
    assert chk.view["tolerance_note"] == "Differences under $0.50 are treated as equal (tenant setting)."
    assert chk.view["diff_status"] == "within tolerance"
    assert check_balance(months=["2026-09"], evidence=ev, claims=[], tolerance_cents=48).corrections
    # tolerance never applies to the ledger reconciliation (our own two records must agree to the cent)
    ev = ac612_evidence(reported=558901)
    ev[3] = cycle("2026-09", 15, 558901, txns=ev[3].content["ledger_transactions"])
    chk = check_balance(months=["2026-09"], evidence=ev, claims=[], tolerance_cents=500)
    assert (EscalationReason.EVIDENCE_CONFLICT, "R-61.LEDGER_UNRECONCILED") in reasons(chk)


# ------------------------------------------------------------------ AC-61.1 property test (seeded, 10,000 cases)
N_PROPERTY = 10_000


def _random_case(rng: random.Random):
    """Random ground truth with known reconciliation, then random perturbations and damage."""
    months_all = [f"2026-{m:02d}" for m in range(1, 13)]
    first = rng.randrange(2, 10)
    disputed = sorted(rng.sample(months_all[first:first + 3], rng.randint(1, 2)))
    if rng.random() < 0.03:
        disputed.append(rng.choice(["2026-13", "x", ""]))
    lo, hi = months_all.index(disputed[0]) - 2, months_all.index(max(m for m in disputed if m in months_all)) + 2
    day = rng.choice([5, 15, 28])
    bal = rng.randint(0, 900_000)
    ev, truth = [], {}
    postings_by_month: dict[str, list] = {}
    n = 0
    for i in range(max(lo, 0), min(hi, 11) + 1):
        m = months_all[i]
        for _ in range(rng.randint(0, 4)):
            n += 1
            d = date(2026, i + 1, rng.randint(1, 28))
            postings_by_month.setdefault(m, []).append(txn(f"T{n:04d}", d.isoformat(), rng.randint(-50_000, 50_000)))
    all_txns = [t for ts in postings_by_month.values() for t in ts]
    start_date = date(2026, max(lo, 0) + 1, day)
    for i in range(max(lo, 0), min(hi, 11) + 1):
        m = months_all[i]
        cd = date(2026, i + 1, day)
        rec = bal + sum(t["amount_cents"] for t in all_txns if start_date < date.fromisoformat(t["posted_date"]) <= cd)
        truth[m] = rec
        pd = rng.choice([0, 0, rng.randint(0, 50_000)])
        rb = rec if rng.random() < 0.6 else rec + rng.choice([1, -1, rng.randint(-90_000, 90_000)])
        rp = pd if rng.random() < 0.7 else rng.randint(0, 60_000)
        rec_stored = rec if rng.random() < 0.8 else rec + rng.choice([1, -7, rng.randint(-90_000, 90_000)])
        e = cycle(m, day, rec_stored, pd, rb, rp, txns=postings_by_month.get(m, []))
        c = e.content
        if rng.random() < 0.03:
            c.pop(rng.choice(["balance_cents", "reported_balance_cents", "past_due_cents", "reported_past_due_cents"]))
        if rng.random() < 0.02:
            c["balance_cents"] = str(c.get("balance_cents"))
        if rng.random() < 0.02 and c["ledger_transactions"]:
            c["ledger_transactions"][0] = {**c["ledger_transactions"][0], "posted_date": "garbage"}
        ev.append(e)
    if rng.random() < 0.15:                                    # drop some cycles (missing data, gaps, no agreed)
        ev = [e for e in ev if rng.random() > 0.3]
    claims = []
    for k in range(rng.randint(0, 2)):
        amt = rng.choice([abs(t["amount_cents"]) for t in all_txns] + [12_345]) if all_txns else 12_345
        claims.append(claim(f"I paid ${amt // 100}.{amt % 100:02d} on 2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}.",
                            f"C{k + 1}"))
    tol = rng.choice([0, 0, 0, 1, 50, 10_000])
    return disputed, ev, claims, tol


def _independent_truth(months, ev):
    """Recompute, without the rule's code, whether the ledger reconciles: one running chain from the agreed balance
    checked at EVERY disputed cycle (PM ruling 2026-12-08 (3)). None when it cannot be decided."""
    good = sorted({m for m in months if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m or "")})
    if not good:
        return None
    by = {e.evidence_id: e.content for e in ev}
    y, mo = int(good[0][:4]), int(good[0][5:7])
    prev = [f"{y}-{mo - k:02d}" if mo - k >= 1 else f"{y - 1}-{12 + mo - k:02d}" for k in (1, 2)]
    agreed = next((by[f"EV-CYCLE-{m}"] for m in prev if f"EV-CYCLE-{m}" in by), None)
    if agreed is None or any(f"EV-CYCLE-{m}" not in by for m in good):
        return None
    try:
        a = date.fromisoformat(agreed["cycle_date"])
        txns = {t["txn_id"]: t for c in by.values() for t in c.get("ledger_transactions", [])}
        verdicts = []
        for m in good:
            row = by[f"EV-CYCLE-{m}"]
            r = date.fromisoformat(row["cycle_date"])
            s = agreed["balance_cents"] + sum(t["amount_cents"] for t in txns.values()
                                              if a < date.fromisoformat(t["posted_date"]) <= r)
            if not (isinstance(s, int) and isinstance(row["balance_cents"], int)):
                return None
            verdicts.append(s == row["balance_cents"])
        return all(verdicts)
    except (ValueError, TypeError, KeyError):
        return None


def test_ac61_1_property_no_verify_with_mismatch_no_data_or_unreconciled_ledger():
    rng = random.Random("r61-ac61.1-property-v1")
    seen = {"verify": 0, "modify": 0, "escalate": 0, "unreconciled": 0, "no_data": 0, "mismatch": 0}
    for _ in range(N_PROPERTY):
        months, ev, claims, tol = _random_case(rng)
        chk = check_balance(months=months, evidence=ev, claims=claims, tolerance_cents=tol)
        reasons_ = {f.reason for f in chk.escalations}
        corrected = {(c.month, c.field) for c in chk.corrections}
        for r in chk.rows:
            if r.result == MonthResult.NO_DATA:
                seen["no_data"] += 1
                assert EscalationReason.EVIDENCE_MISSING in reasons_, (months, r)
            if r.result == MonthResult.MISMATCH:
                seen["mismatch"] += 1
                assert (r.cycle_month, r.field) in corrected or reasons_, (months, r)
        truth = _independent_truth(months, ev)
        if truth is False:
            seen["unreconciled"] += 1
            # conflict, or EVIDENCE_MISSING when a ledger month or posting could not be read (fail safe)
            assert chk.corrections == () and reasons_ & {EscalationReason.EVIDENCE_CONFLICT,
                                                         EscalationReason.EVIDENCE_MISSING}
        if chk.view["reconciled"] is True:
            assert truth is True, months
        if chk.corrections:
            assert truth is True and chk.view["reconciled"] is True
            for c in chk.corrections:
                row = next(r for r in chk.rows if r.field == c.field)
                assert c.corrected == row.record and c.reported == row.reported
        would_verify = not chk.escalations and not chk.corrections
        if would_verify:
            seen["verify"] += 1
            assert truth is True and chk.rows and all(r.result == MonthResult.MATCH for r in chk.rows)
            for r in chk.rows:
                assert abs(int(r.reported) - int(r.record)) <= tol
        elif chk.escalations:
            seen["escalate"] += 1
        else:
            seen["modify"] += 1
    # the invariants must be exercised, not vacuous
    assert min(seen.values()) >= 100, seen


# ------------------------------------------------------------------ AC-61.5 checklist
def test_ac61_5_balance_checklist_requires_ledger_window_and_balance_recon():
    req = [e["step_type"] for e in inv.checklist(["BALANCE"], has_letter=True)]
    assert {"LEDGER_WINDOW", "BALANCE_RECON", "ACDV_FIELDS", "ATTACHMENT", "SOR_ACCOUNT", "NOTES_STRUCTURED",
            "NOTES_FREE_TEXT", "FURNISHING_RECORD", "PRIOR_DISPUTES", "CLAIM_EXTRACTION"} == set(req)
    assert "CLAIM_EXTRACTION" not in [e["step_type"] for e in inv.checklist(["BALANCE"], has_letter=False)]
    assert "BALANCE_RECON" in inv.SYSTEM_STEP_TYPES and inv.PLAIN_LABELS["BALANCE_RECON"]
    steps = [{"step_type": s, "result": "FOUND"} for s in req if s != "BALANCE_RECON"]
    assert [e["step_type"] for e in inv.missing_required(steps, ["BALANCE"], has_letter=True)] == ["BALANCE_RECON"]
    manual = steps + [{"step_type": "MANUAL_CHECK", "result": "FOUND", "covers_step_type": "BALANCE_RECON"}]
    assert inv.missing_required(manual, ["BALANCE"], has_letter=True) == []
    # PAYMENT_HISTORY's checklist is unchanged
    assert "BALANCE_RECON" not in [e["step_type"] for e in inv.checklist(["PAYMENT_HISTORY"], has_letter=True)]


# ------------------------------------------------------------------ synthetic stratum vs the rule
def test_generated_balance_stratum_agrees_with_rule_and_is_deterministic():
    from disputes.contracts_bridge import acdv_to_dispute
    from disputes.rules.evidence import gather_evidence
    from synthgen import balance as sb

    out = sb.build_balance_cases(20261208, per_scenario=15)
    again = sb.build_balance_cases(20261208, per_scenario=15)
    assert out == again
    assert all(a["synthetic"] and a["balance_schema"] == sb.BALANCE_SCHEMA for a in out["accounts"])
    disagreements = []
    for env, acct, lab in zip(out["acdvs"], out["accounts"], out["labels"]):
        class _Sor:
            def get_account(self, n, _a=acct):
                return _a
        months = lab["gold"]["disputed_months"]
        ev = gather_evidence(acdv_to_dispute(env), _Sor(), months, NOW)
        claims = [Claim(c["claim_id"], c["quote"], c["quote"], c["source"], tuple(c["span"]), c["claim_type"],
                        tuple(c["months"])) for c in lab["claims"]]
        chk = check_balance(months=months, evidence=ev, claims=claims)
        g = lab["gold"]
        got = {f.reason.value for f in chk.escalations}
        # The oracle's CLAIM_UNRESOLVED from a non-CONTRADICTED finding is decide()'s K1, not this checker's.
        want = set(g["escalation_reasons"]) - ({"CLAIM_UNRESOLVED"} if not any(c.get("payment") for c in lab["claims"]) else set())
        modify = g["outcome"] == "MODIFY"
        if got != want or modify != bool(chk.corrections) or (modify and [
                {"month": c.month, "field": c.field, "reported": c.reported, "corrected": c.corrected}
                for c in chk.corrections] != g["corrections"]):
            disagreements.append((lab["scenario"], g["outcome"], sorted(want), sorted(got)))
    assert disagreements == []
    scen = {l["scenario"] for l in out["labels"]}
    assert scen == set(sb.BALANCE_SCENARIOS)


# ------------------------------------------------------------------ templates (UX-61.1-61.7)
@pytest.fixture(scope="module")
def jenv():
    return Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html"]))


def render(jenv, b):
    return jenv.from_string('{% from "_balance_section.html" import balance_section %}{{ balance_section(b) }}').render(b=b)


def render_export(jenv, b):
    return jenv.from_string('{% from "_balance_export.html" import balance_export %}{{ balance_export(b) }}').render(b=b)


def test_templates_obey_strict_csp():
    for name in ("_balance_section.html", "_balance_export.html"):
        src = (TEMPLATES / name).read_text(encoding="utf-8")
        assert "style=" not in src and "<script" not in src.lower() and "onclick" not in src.lower()


def test_render_modify_case(jenv):
    v = check_balance(months=["2026-09"], evidence=ac612_evidence(),
                      claims=[claim("I paid $233 on 9 Sep <script>alert(1)</script>")]).view
    html = render(jenv, v)
    assert 'data-testid="balance-headline">Reported $5,822.00 on 15 Sep 2026.' in html
    assert re.search(r'<td class="num">−\$233\.00</td>', html)
    assert "Matches the consumer's claim" in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "+$233.00" in html and "differs" in html and "reconciles" in html
    assert "bal-bad" not in html and "balance-disagree-note" not in html
    x = render_export(jenv, v)
    assert "EV-CYCLE-2026-08" in x and "EV-CYCLE-2026-09" in x and "Ledger T0024" in x
    assert x.index("Last agreed balance") < x.index("Payment, 9 Sep 2026") < x.index("Ledger sum") < x.index("Reported vs our record")
    lines = export_lines(v)
    assert lines[0] == "Balance" and any("T0024" in ln and "EV-CYCLE-2026-09" in ln for ln in lines)


def test_render_unreconciled_has_red_row_and_no_correction_wording(jenv):
    ev = ac612_evidence()
    ev[3] = cycle("2026-09", 15, 563000, rbal=582200, txns=ev[3].content["ledger_transactions"])
    html = render(jenv, check_balance(months=["2026-09"], evidence=ev, claims=[]).view)
    assert 'class="bal-recon bal-bad"' in html and "our records disagree" in html
    assert "The system never picks one; a supervisor decides." in html
    assert "correct" not in re.sub(r"<[^>]+>", " ", html).lower()


def test_render_unmatched_claim_amber_row_with_manual_step_link(jenv):
    v = check_balance(months=["2026-09"], evidence=ac612_evidence(reported=558900),
                      claims=[claim("I made a payment of $500.00 on 2 Sep 2026.")]).view
    html = render(jenv, v)
    assert 'class="bal-nopost" data-testid="balance-no-posting"' in html
    assert "No posting found for the claimed payment of $500.00 on 2 Sep 2026" in html
    assert 'href="#manual-step"' in html


def test_render_no_agreed_balance_panel(jenv):
    ev = [e for e in ac612_evidence() if e.evidence_id not in ("EV-CYCLE-2026-07", "EV-CYCLE-2026-08")]
    html = render(jenv, check_balance(months=["2026-09"], evidence=ev, claims=[]).view)
    assert 'class="alert alert-warn" role="status" data-testid="balance-no-agreed"' in html
    assert "no agreed starting balance" in html and 'href="#manual-step"' in html
    assert "balance-diff-row" not in html and "Reported vs our record" not in html
    assert "balance-recon" not in html


def test_render_folds_more_than_eight_postings_keeping_claimed_visible(jenv):
    ev = ac612_evidence(reported=558900)
    extra = [txn(f"T09{i:02d}", f"2026-09-{i + 1:02d}", 100) for i in range(10)]
    ev[3] = cycle("2026-09", 15, 558900 + 1000, txns=ev[3].content["ledger_transactions"] + extra)
    v = check_balance(months=["2026-09"], evidence=ev, claims=[claim("I paid $15.00 on 12 Sep 2026.")]).view
    assert v["reconciled"] and v["fold"] and len(v["postings"]) == 13
    assert len(v["postings_shown"]) == 8 and v["folded_count"] == 5
    assert "T0025" in {p["txn_id"] for p in v["postings_shown"]}
    html = render(jenv, v)
    shown, folded = html.split('data-testid="balance-fold"')
    assert 'data-txn="T0025"' in shown and 'data-txn="T0025"' not in folded
    assert "5 more postings" in folded


def test_money_format():
    assert money(0) == "$0.00" and money(123456) == "$1,234.56" and money(-5) == "−$0.05"
    assert money(5, signed=True) == "+$0.05" and money(None) == "—"
