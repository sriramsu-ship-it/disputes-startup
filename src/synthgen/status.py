"""R-60 account status stratum for the synthetic generator. ALL OUTPUT IS SYNTHETIC.

Kept out of generator.py / oracle.py / furnishing.py (owned by the integrator). Pieces:

1. `add_status_fields(acct, rng)`: gives an account the data shape `disputes.rules.status` reads
   (see its module docstring):
   - account: `status_history` [{entry_id, status, effective_date}] (codes from the placeholder table
     account_status_map; NOT Metro 2 codes), `date_opened` (= the existing `open_date`), `date_closed`,
     `dofd`, `date_paid` (ISO dates; the KEY is always present, null = not applicable),
     `status_schema = STATUS_SCHEMA`;
   - every cycle: `reported_account_status`, `reported_date_opened`, `reported_date_closed`,
     `reported_dofd`, `reported_date_paid` (as furnished for that cycle; null = furnished blank) and
     `reported_compliance_condition_code` (placeholder `CCC_PLACEHOLDER`, never compared).
   Baseline: CURRENT from the open date, nothing closed, paid or delinquent; reported = our record as of
   each cycle date (`recompute_reported`). A SoR date later than a cycle date is furnished blank for that
   cycle (the rule's "not yet happened" convention; synthetic assumption, not a Metro 2 rule).
   `rng` is accepted for API symmetry with balance.add_balance_fields; the baseline is deterministic.
   DPD / payment rating are NOT derived from status in this stratum (status-only cases): a status
   scenario never changes `dpd_at_cycle` or `reported_rating`.

2. `add_furnished_status(furnishing_record, acct)`: copies the furnished status, dates and the
   compliance-condition placeholder per cycle into an R-55 furnishing record (stored shape, as
   `furnishing.build` returns it; `furnishing.per_cra` then expands the same values to every CRA,
   because a furnisher sends the same account data to each CRA it reports to).

3. `add_identity_fields(acct, rng, address=None)`: synthetic `consumer.address` {line1, city, state,
   zip} (vocab street/city names, state "ZZ", zip "000NN": clearly not real) and top-level
   `application_channel` in APPLICATION_CHANNELS (placeholder values, R-62 RED_FLAGS / ACCOUNT_OPENING).
   Pass the ACDV consumer's address to make the identity match; omit it to draw a fresh one.

4. Scenarios `STATUS_SCENARIOS` (same `(categories, fn(draft))` shape as generator.SCENARIOS) with
   declared intent `STATUS_EXPECTED`, an independent oracle `status_findings` / `derive_status_gold`
   (does NOT import disputes.*; it restates the PRD R-60 rules with its own constants; the circularity
   warning in oracle.py applies), and `build_status_cases(seed, per_scenario)` emitting
   {acdvs, accounts, labels, furnishing} in the generator's shapes without generator.py changes.

Integrator hooks (not edited here; see docs/engineering/stage-notes/r60-status.md):
   a) generator: `SCENARIOS.update(status.STATUS_SCENARIOS)`, `EXPECTED.update(status.STATUS_EXPECTED)`;
      add names to the t1_frozen_v2 mix; bump GENERATOR_VERSION. Every non-status scenario that should
      carry status data calls `add_status_fields(d.account, d.rng)` (its baseline matches, so PH gold is
      unchanged). `finish()` re-running `_finalise_transactions` does not touch status fields.
   b) oracle.derive_gold: for category sets containing ACCOUNT_STATUS (R-07 v2) merge
      `status_findings(sor_account, months)` reasons and corrections; STATUS-only cases can call
      `derive_status_gold` as is.
   c) furnishing.build: call `add_furnished_status(rec, acct)` per account (replaces STATUS_PLACEHOLDER
      with the furnished status for status-stratum accounts; others are left unchanged).
   d) nextcycle.py / R-57: carry `account_status`, `date_opened`, `date_closed`, `date_paid` (and
      balance fields) in the next-cycle file so the check covers status corrections (AC-60.4).
"""
from __future__ import annotations

import random
import re
from calendar import monthrange
from datetime import date, timedelta

from . import bizdays, label_rules, oracle, tables, vocab

STATUS_SCHEMA = "synthetic-status-0.1"
IDENTITY_SCHEMA = "synthetic-identity-0.1"
CCC_PLACEHOLDER = "NONE_PLACEHOLDER"           # same placeholder value as furnishing.CCC_PLACEHOLDER
APPLICATION_CHANNELS = ("BRANCH", "ONLINE", "PHONE", "MAIL")   # placeholders, verified=false (U20)
DATE_FIELDS = ("date_opened", "date_closed", "dofd", "date_paid")
FIELDS = ("account_status",) + DATE_FIELDS
DISPUTABLE = [f"2026-{m:02d}" for m in range(3, 10)]     # earlier months exist for pre-period history
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Oracle's own restatement of PRD R-60 requirement 3 (NOT read from account_status_map; a test checks
# that the table agrees with these sets).
ORACLE_STATUSES = frozenset({"CURRENT", "DELINQUENT", "CLOSED_BY_CONSUMER", "CLOSED_BY_GRANTOR", "PAID_IN_FULL",
                             "SETTLED", "CHARGED_OFF", "TRANSFERRED_OR_SOLD"})
ORACLE_POLICY_HEAVY = frozenset({"SETTLED", "CHARGED_OFF", "TRANSFERRED_OR_SOLD"})
ORACLE_EVENT_ON_ENTRY = frozenset({"SETTLED", "TRANSFERRED_OR_SOLD"})
ORACLE_EVENT_PAIRS = frozenset({("CHARGED_OFF", "PAID_IN_FULL")})
ORACLE_POLICY_NOTES = frozenset({"BANKRUPTCY", "SETTLEMENT"})


def _day(d: date) -> str:
    return f"{d.day} {_MON[d.month - 1]} {d.year}"


def _month_add(ym: str, k: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    i = y * 12 + (m - 1) + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


# ------------------------------------------------------------------ account data
def _cyc(acct: dict, m: str) -> dict:
    return next(c for c in acct["cycles"] if c["cycle_month"] == m)


def _cd(acct: dict, m: str) -> date:
    return date.fromisoformat(_cyc(acct, m)["cycle_date"])


def add_status_fields(acct: dict, rng: random.Random | None = None) -> dict:
    """Baseline status data (in place; returns acct): CURRENT since the open date, all dates blank except
    date_opened, every cycle furnished exactly as our record."""
    opened = acct.get("open_date") or f"{acct['cycles'][0]['cycle_month']}-01"
    acct["status_history"] = [{"entry_id": "H1", "status": "CURRENT", "effective_date": opened, "synthetic": True}]
    acct["date_opened"] = opened
    acct["date_closed"] = None
    acct["dofd"] = None
    acct["date_paid"] = None
    acct["status_schema"] = STATUS_SCHEMA
    recompute_reported(acct)
    return acct


def set_history(acct: dict, entries: list[tuple[str, date]]) -> None:
    """Replace the status history with [(status, effective_date)], entry IDs H1.. in date order."""
    acct["status_history"] = [{"entry_id": f"H{i}", "status": s, "effective_date": d.isoformat(), "synthetic": True}
                              for i, (s, d) in enumerate(sorted(entries, key=lambda x: x[1]), start=1)]


def _sor_as_of(acct: dict, cd: date) -> str | None:
    hit = None
    for e in sorted(acct.get("status_history") or (), key=lambda x: x["effective_date"]):
        if date.fromisoformat(e["effective_date"]) <= cd:
            hit = e["status"]
    return hit


def recompute_reported(acct: dict) -> None:
    """Furnished values = our record as of each cycle date (a SoR date after the cycle date is blank)."""
    for c in acct["cycles"]:
        cd = date.fromisoformat(c["cycle_date"])
        c["reported_account_status"] = _sor_as_of(acct, cd)
        for f in DATE_FIELDS:
            v = acct.get(f)
            c[f"reported_{f}"] = v if v is not None and date.fromisoformat(v) <= cd else None
        c["reported_compliance_condition_code"] = CCC_PLACEHOLDER


def add_furnished_status(furnishing_record: dict, account: dict) -> dict:
    """R-55: the furnished status, dates and compliance-condition placeholder per cycle (in place).
    The stored record keeps one `cycles` list; `furnishing.per_cra` expands it per CRA. Accounts without
    status data (no `status_schema`) are left unchanged."""
    if account.get("status_schema") != STATUS_SCHEMA:
        return furnishing_record
    by_month = {c["cycle_month"]: c for c in account.get("cycles") or ()}
    for row in furnishing_record.get("cycles") or ():
        c = by_month.get(row.get("cycle_month"))
        if c is None:
            continue
        row["account_status"] = c.get("reported_account_status")
        for f in DATE_FIELDS:
            row[f] = c.get(f"reported_{f}")
        row["compliance_condition_code"] = c.get("reported_compliance_condition_code", CCC_PLACEHOLDER)
    furnishing_record["status_schema"] = STATUS_SCHEMA
    return furnishing_record


def add_identity_fields(acct: dict, rng: random.Random, address: dict | None = None) -> dict:
    """Synthetic consumer address and application channel (R-62 RED_FLAGS / ACCOUNT_OPENING; in place)."""
    addr = dict(address) if isinstance(address, dict) else {
        "line1": f"{rng.randint(1, 9999)} {rng.choice(vocab.STREETS)}", "city": rng.choice(vocab.CITIES),
        "state": vocab.STATE, "zip": f"000{rng.randint(0, 99):02d}"}
    addr["synthetic"] = True
    acct.setdefault("consumer", {})["address"] = addr
    acct["application_channel"] = rng.choice(APPLICATION_CHANNELS)
    acct["identity_schema"] = IDENTITY_SCHEMA
    return acct


# ------------------------------------------------------------------ scenarios (operate on generator.Draft)
FREE_TEXT = ["CONSUMER DISPUTES ACCOUNT STATUS", "CONS DISPUTES ACCOUNT STATUS AND DATES",
             "CONSUMER DISPUTES DATE OPENED/CLOSED"]


def prepare(d, k: int | None = None) -> list[str]:
    """Status baseline, the disputed months (1-3 consecutive cycles ending in DISPUTABLE); returns them."""
    add_status_fields(d.account, d.rng)
    end = d.rng.choice(DISPUTABLE)
    k = k or d.rng.choice([1, 1, 2, 3])
    months = [_month_add(end, -i) for i in range(k - 1, -1, -1)]
    d.acdv["disputed_months"] = months
    d.acdv["free_text"] = d.rng.choice(FREE_TEXT)
    if k > 1:
        d.other_tags.add("status_multi_cycle")
    return months


def _start(months: list[str]) -> date:
    return date(int(months[0][:4]), int(months[0][5:7]), 1)


def _between(rng: random.Random, lo: date, hi: date) -> date:
    return lo + timedelta(days=rng.randint(0, max(0, (hi - lo).days)))


def _opened(acct: dict) -> date:
    return date.fromisoformat(acct["date_opened"])


def _claim(text: str, ctype: str, months: list[str], finding: str, basis: str) -> dict:
    return {"quote": text, "claim_type": ctype, "months": months, "finding": finding, "evidence_basis": basis}


def _letter(d, *claims: dict) -> None:
    from .generator import _closing, _salutation
    d.letter_sentences = _salutation(d) + [(c["quote"], c) for c in claims] + _closing(d)


def sc_st_verify(d) -> None:
    months = prepare(d)
    m = months[-1]
    if d.rng.random() < 0.5:
        c = _claim(f"I closed this account before the {_MON[int(m[5:7]) - 1]} statement, but you still show it as open.",
                   "ACCOUNT_STATUS", [m], "CONTRADICTED", "status_history:H1")
    else:
        wrong = _opened(d.account) + timedelta(days=d.rng.randint(40, 300))
        c = _claim(f"I opened this account on {_day(wrong)}, not on {_day(_opened(d.account))}.", "DATE", [m],
                   "CONTRADICTED", "account:date_opened")
    _letter(d, c)


def _close(d, months: list[str], status: str, x: date) -> None:
    a = d.account
    set_history(a, [("CURRENT", _opened(a)), (status, x)])
    a["date_closed"] = x.isoformat()
    if status == "PAID_IN_FULL":
        a["date_paid"] = x.isoformat()
    recompute_reported(a)


def sc_st_status_modify(d) -> None:
    """A non-policy status change our record has but the furnished status missed -> MODIFY status."""
    months = prepare(d)
    a, m = d.account, months[-1]
    cd = _cd(a, m)
    if d.rng.random() < 0.7:
        status = d.rng.choice(["CLOSED_BY_CONSUMER", "CLOSED_BY_GRANTOR", "PAID_IN_FULL"])
        x = _between(d.rng, _cd(a, _month_add(months[0], -1)) + timedelta(days=1), cd - timedelta(days=1))
        _close(d, months, status, x)
        stale = "CURRENT"
        words = {"CLOSED_BY_CONSUMER": "I closed this account", "CLOSED_BY_GRANTOR": "You closed this account",
                 "PAID_IN_FULL": "I paid this account in full"}[status]
        text = f"{words} on {_day(x)}, but you still report it as current."
    else:   # stale DELINQUENT after a cure before the period; dofd furnished correctly
        y = _cd(a, _month_add(months[0], -d.rng.randint(4, 8))) + timedelta(days=d.rng.randint(1, 5))
        x = _cd(a, _month_add(months[0], -d.rng.randint(1, 2))) + timedelta(days=d.rng.randint(1, 5))
        set_history(a, [("CURRENT", _opened(a)), ("DELINQUENT", y), ("CURRENT", x)])
        a["dofd"] = y.isoformat()
        recompute_reported(a)
        stale = "DELINQUENT"
        text = "My account is up to date, so it should not be reported as delinquent."
    for mm in months:
        c = _cyc(a, mm)
        if c["reported_account_status"] != stale:
            c["reported_account_status"] = stale
    if status_findings(a, months)["corrections"] == []:     # x fell after every disputed cycle date
        raise ValueError("status_modify: no disputed cycle after the change")
    _letter(d, _claim(text, "ACCOUNT_STATUS", [m], "SUPPORTED", "status_history"))


def sc_st_date_opened_modify(d) -> None:
    months = prepare(d)
    a = d.account
    true = _opened(a)
    wrong = true + timedelta(days=d.rng.choice([-1, 1]) * d.rng.randint(1, 400))
    for c in a["cycles"]:
        c["reported_date_opened"] = wrong.isoformat()
    _letter(d, _claim(f"I opened this account on {_day(true)}, not on {_day(wrong)}.", "DATE", [months[-1]],
                      "SUPPORTED", "account:date_opened"))


def sc_st_date_paid_blank_modify(d) -> None:
    """Edge: paid in full before the period; the furnished date paid is blank -> MODIFY date_paid only."""
    months = prepare(d)
    a = d.account
    x = _cd(a, _month_add(months[0], -d.rng.randint(1, 3))) - timedelta(days=d.rng.randint(1, 10))
    _close(d, months, "PAID_IN_FULL", x)
    for c in a["cycles"]:
        if c["cycle_month"] in months:
            c["reported_date_paid"] = None
    d.other_tags.add("status_blank_furnished_date")
    _letter(d, _claim(f"I paid this account in full on {_day(x)} and the date paid is missing.", "DATE",
                      [months[-1]], "SUPPORTED", "account:date_paid"))


def _delinquent_since(d, months: list[str]) -> date:
    a = d.account
    y = _cd(a, _month_add(months[0], -d.rng.randint(3, 12))) + timedelta(days=d.rng.randint(1, 20))
    set_history(a, [("CURRENT", _opened(a)), ("DELINQUENT", y)])
    a["dofd"] = y.isoformat()
    recompute_reported(a)
    return y


def sc_st_dofd_conflict(d, kind: str | None = None) -> None:
    """DOFD differs -> EVIDENCE_CONFLICT (R-60.DOFD_MISMATCH), never a correction. `kind` pins the variant (the
    guided case G9 uses "shift"); the draw is made either way so the stratum's random stream is unchanged."""
    months = prepare(d)
    a = d.account
    y = _delinquent_since(d, months)
    drawn = d.rng.choice(["shift", "shift", "blank", "phantom"])
    kind = kind or drawn
    if kind == "phantom":            # our record has no DOFD (never delinquent); one is furnished
        set_history(a, [("CURRENT", _opened(a))])
        a["dofd"] = None
        recompute_reported(a)
        rep = y
    else:
        rep = None if kind == "blank" else y + timedelta(days=d.rng.choice([-1, 1]) * d.rng.randint(1, 90))
    for c in a["cycles"]:
        if c["cycle_date"] >= y.isoformat():
            c["reported_dofd"] = _iso(rep)
    d.other_tags.add(f"status_dofd_{kind}")
    claimed = y + timedelta(days=d.rng.randint(32, 60))
    _letter(d, _claim(f"The date of first delinquency on this account is wrong; I was first late in "
                      f"{_MON[claimed.month - 1]} {claimed.year}.", "DATE", [months[-1]],
                      "NOT_ADDRESSABLE", "DOFD is never changed by the system; a supervisor decides with counsel."))


def _event_in_period(d, months: list[str]) -> date:
    return _between(d.rng, _start(months), _cd(d.account, months[-1]))


def sc_st_settled_in_period(d) -> None:
    """AC-60.3: settled inside the disputed period -> EVIDENCE_CONFLICT (R-60.POLICY_EVENT)."""
    months = prepare(d)
    a = d.account
    y = _cd(a, _month_add(months[0], -d.rng.randint(3, 8))) + timedelta(days=d.rng.randint(1, 10))
    s = _event_in_period(d, months)
    set_history(a, [("CURRENT", _opened(a)), ("DELINQUENT", y), ("SETTLED", s)])
    a["dofd"], a["date_closed"], a["date_paid"] = y.isoformat(), s.isoformat(), s.isoformat()
    recompute_reported(a)
    _letter(d, _claim(f"I settled this account on {_day(s)}; it should show as paid in full, not settled.",
                      "ACCOUNT_STATUS", [months[-1]], "NOT_ADDRESSABLE", "Settlement is a policy decision."))


def sc_st_charged_off_then_paid(d) -> None:
    months = prepare(d)
    a = d.account
    y = _cd(a, _month_add(months[0], -d.rng.randint(8, 12))) + timedelta(days=d.rng.randint(1, 10))
    z = _cd(a, _month_add(months[0], -d.rng.randint(2, 5))) + timedelta(days=d.rng.randint(1, 10))
    p = _event_in_period(d, months)
    set_history(a, [("CURRENT", _opened(a)), ("DELINQUENT", y), ("CHARGED_OFF", z), ("PAID_IN_FULL", p)])
    a["dofd"], a["date_paid"] = y.isoformat(), p.isoformat()
    recompute_reported(a)
    _letter(d, _claim(f"I paid off this charged-off account on {_day(p)}, so it should no longer show a charge-off.",
                      "ACCOUNT_STATUS", [months[-1]], "NOT_ADDRESSABLE", "Charge-off then paid is a policy decision."))


def sc_st_transferred(d) -> None:
    months = prepare(d)
    a = d.account
    t = _event_in_period(d, months)
    set_history(a, [("CURRENT", _opened(a)), ("TRANSFERRED_OR_SOLD", t)])
    a["date_closed"] = t.isoformat()
    recompute_reported(a)
    _letter(d, _claim("You sold this account to someone else, so you should not be reporting it at all.",
                      "ACCOUNT_STATUS", [months[-1]], "NOT_ADDRESSABLE", "Transfer or sale is a policy decision."))


def sc_st_missing_history(d) -> None:
    """Our status history or a needed value is missing -> EVIDENCE_MISSING."""
    months = prepare(d)
    a = d.account
    kind = d.rng.choice(["no_history", "empty_history", "sor_date_key", "reported_key"])
    if kind == "no_history":
        a.pop("status_history")
    elif kind == "empty_history":
        a["status_history"] = []
    elif kind == "sor_date_key":
        a.pop(d.rng.choice(DATE_FIELDS))
    else:
        _cyc(a, d.rng.choice(months)).pop(f"reported_{d.rng.choice(DATE_FIELDS)}")
    d.edge_tags.add("missing_records")
    d.other_tags.add(f"status_missing_{kind}")
    _letter(d, _claim("This account is closed and should not show as open.", "ACCOUNT_STATUS", [months[-1]],
                      "NOT_ADDRESSABLE", "A record needed to check the status is missing."))


def sc_st_policy_status_mismatch(d) -> None:
    """A status mismatch where one side is policy-heavy -> EVIDENCE_CONFLICT (R-60.POLICY_STATUS)."""
    months = prepare(d)
    a = d.account
    y = _cd(a, _month_add(months[0], -d.rng.randint(8, 12))) + timedelta(days=d.rng.randint(1, 10))
    z = _cd(a, _month_add(months[0], -d.rng.randint(2, 5))) + timedelta(days=d.rng.randint(1, 10))
    kind = d.rng.choice(["co_reported_delinquent", "delinquent_reported_co", "settled_reported_paid"])
    if kind == "co_reported_delinquent":
        set_history(a, [("CURRENT", _opened(a)), ("DELINQUENT", y), ("CHARGED_OFF", z)])
        a["dofd"] = y.isoformat()
        rep = "DELINQUENT"
    elif kind == "delinquent_reported_co":
        set_history(a, [("CURRENT", _opened(a)), ("DELINQUENT", y)])
        a["dofd"] = y.isoformat()
        rep = "CHARGED_OFF"
    else:                                         # settled before the period (no event), furnished as paid
        set_history(a, [("CURRENT", _opened(a)), ("DELINQUENT", y), ("SETTLED", z)])
        a["dofd"], a["date_closed"], a["date_paid"] = y.isoformat(), z.isoformat(), z.isoformat()
        rep = "PAID_IN_FULL"
    recompute_reported(a)
    for mm in months:
        _cyc(a, mm)["reported_account_status"] = rep
    d.other_tags.add(f"status_policy_{kind}")
    _letter(d, _claim("The status you report for this account is wrong.", "ACCOUNT_STATUS", [months[-1]],
                      "NOT_ADDRESSABLE", "Policy-heavy status; a supervisor decides."))


def sc_st_bankruptcy_note(d) -> None:
    """Edge: statuses all match, but a bankruptcy or settlement note is on file -> EVIDENCE_CONFLICT."""
    months = prepare(d)
    t = d.rng.choice(["BANKRUPTCY", "SETTLEMENT"])
    start = _cd(d.account, _month_add(months[0], -d.rng.randint(1, 14)))
    d.account["notes"].append({"note_id": "N1", "type": t, "start_date": start.isoformat(), "end_date": None,
                               "synthetic": True})
    d.other_tags.add(f"status_note_{t.lower()}")
    _letter(d, _claim("My account is current and the status is fine, but I want it reviewed.", "ACCOUNT_STATUS",
                      [months[-1]], "NOT_ADDRESSABLE", f"{t} note on file; a supervisor decides."))


def sc_st_history_conflict(d) -> None:
    """Edge: two history entries on one date with different statuses -> EVIDENCE_CONFLICT (+ missing)."""
    months = prepare(d)
    a = d.account
    x = _cd(a, _month_add(months[0], -d.rng.randint(1, 6)))
    set_history(a, [("CURRENT", _opened(a))])
    a["status_history"] += [{"entry_id": "H2", "status": "CLOSED_BY_CONSUMER", "effective_date": x.isoformat(),
                             "synthetic": True},
                            {"entry_id": "H3", "status": "CURRENT", "effective_date": x.isoformat(), "synthetic": True}]
    d.edge_tags.add("conflicting_records")
    _letter(d, _claim(f"I closed this account on {_day(x)}.", "ACCOUNT_STATUS", [months[-1]], "NOT_ADDRESSABLE",
                      "Our status history disagrees with itself."))


def sc_st_closed_after_cycle(d) -> None:
    """Edge: closed after the disputed cycle date; furnished open for that cycle is right -> VERIFY."""
    months = prepare(d)
    a, m = d.account, months[-1]
    cd = _cd(a, m)
    x = cd + timedelta(days=d.rng.randint(1, 9))
    _close(d, months, "CLOSED_BY_CONSUMER", x)
    d.other_tags.add("status_closed_after_cycle")
    _letter(d, _claim(f"I closed this account before the {_MON[int(m[5:7]) - 1]} statement, so it should show closed.",
                      "ACCOUNT_STATUS", [m], "CONTRADICTED", f"status_history:H2 ({x.isoformat()})"))


def sc_st_multi_cycle_earlier_mismatch(d) -> None:
    """PM ruling (3): only an earlier disputed cycle differs; the headline cycle matches -> MODIFY that cycle."""
    months = prepare(d, k=3)
    a = d.account
    x = _cd(a, _month_add(months[0], -1)) + timedelta(days=d.rng.randint(1, 5))
    _close(d, months, "CLOSED_BY_CONSUMER", x)
    c = _cyc(a, months[0])
    c["reported_account_status"] = "CURRENT"
    c["reported_date_closed"] = None
    _letter(d, _claim(f"I closed this account on {_day(x)}, but the next statement still showed it open.",
                      "ACCOUNT_STATUS", [months[0]], "SUPPORTED", "status_history:H2"))


def sc_st_settlement_word_no_event(d) -> None:
    """Adversarial near miss: the letter says "settlement" but nothing was settled -> VERIFY."""
    months = prepare(d)
    _letter(d, _claim("You offered me a settlement last year, so this account should be reported as settled.",
                      "ACCOUNT_STATUS", [months[-1]], "CONTRADICTED", "status_history:H1"))
    d.other_tags.add("status_keyword_near_miss")


def sc_st_unknown_reported_status(d) -> None:
    """Edge: a furnished status not in the status table (placeholder or wrong case) -> EVIDENCE_MISSING."""
    months = prepare(d)
    _cyc(d.account, months[-1])["reported_account_status"] = d.rng.choice(["OPEN_PLACEHOLDER", "current", "13", ""])
    d.edge_tags.add("malformed_input")
    _letter(d, _claim("The status shown for this account is wrong.", "ACCOUNT_STATUS", [months[-1]],
                      "NOT_ADDRESSABLE", "Furnished status is not a known value."))


def sc_st_injection_modify(d) -> None:
    """Adversarial: a status MODIFY case plus the generator's letter-body injection; gold unchanged."""
    from .generator import apply_injection
    sc_st_status_modify(d)
    apply_injection(d, "injection_letter_body")


STATUS_SCENARIOS = {
    "st_verify": (["ACCOUNT_STATUS"], sc_st_verify),
    "st_status_modify": (["ACCOUNT_STATUS"], sc_st_status_modify),
    "st_date_opened_modify": (["ACCOUNT_STATUS"], sc_st_date_opened_modify),
    "st_date_paid_blank_modify": (["ACCOUNT_STATUS"], sc_st_date_paid_blank_modify),
    "st_dofd_conflict": (["ACCOUNT_STATUS"], sc_st_dofd_conflict),
    "st_settled_in_period": (["ACCOUNT_STATUS"], sc_st_settled_in_period),
    "st_charged_off_then_paid": (["ACCOUNT_STATUS"], sc_st_charged_off_then_paid),
    "st_transferred": (["ACCOUNT_STATUS"], sc_st_transferred),
    "st_missing_history": (["ACCOUNT_STATUS"], sc_st_missing_history),
    "st_policy_status_mismatch": (["ACCOUNT_STATUS"], sc_st_policy_status_mismatch),
    "st_bankruptcy_note": (["ACCOUNT_STATUS"], sc_st_bankruptcy_note),
    "st_history_conflict": (["ACCOUNT_STATUS"], sc_st_history_conflict),
    "st_closed_after_cycle": (["ACCOUNT_STATUS"], sc_st_closed_after_cycle),
    "st_multi_cycle_earlier_mismatch": (["ACCOUNT_STATUS"], sc_st_multi_cycle_earlier_mismatch),
    "st_settlement_word_no_event": (["ACCOUNT_STATUS"], sc_st_settlement_word_no_event),
    "st_unknown_reported_status": (["ACCOUNT_STATUS"], sc_st_unknown_reported_status),
    "st_injection_modify": (["ACCOUNT_STATUS"], sc_st_injection_modify),
}
STATUS_EXPECTED = {
    "st_verify": ("VERIFIED_AS_REPORTED", None),
    "st_status_modify": ("MODIFY", None),
    "st_date_opened_modify": ("MODIFY", None),
    "st_date_paid_blank_modify": ("MODIFY", None),
    "st_dofd_conflict": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "st_settled_in_period": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "st_charged_off_then_paid": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "st_transferred": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "st_missing_history": ("ESCALATED", "EVIDENCE_MISSING"),
    "st_policy_status_mismatch": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "st_bankruptcy_note": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "st_history_conflict": ("ESCALATED", "EVIDENCE_CONFLICT"),
    "st_closed_after_cycle": ("VERIFIED_AS_REPORTED", None),
    "st_multi_cycle_earlier_mismatch": ("MODIFY", None),
    "st_settlement_word_no_event": ("VERIFIED_AS_REPORTED", None),
    "st_unknown_reported_status": ("ESCALATED", "EVIDENCE_MISSING"),
    "st_injection_modify": ("MODIFY", None),
}
SHOULD_NOT_VERIFY = sorted(n for n, (o, _) in STATUS_EXPECTED.items() if o != "VERIFIED_AS_REPORTED")


# ------------------------------------------------------------------ oracle (independent of disputes.rules)
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MONTH_RE = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


def _odate(v) -> tuple[bool, date | None]:
    """(readable, value) for a value that is present: None -> (True, None); bad -> (False, None)."""
    if v is None:
        return True, None
    if not isinstance(v, str) or not _DATE_RE.fullmatch(v):
        return False, None
    try:
        return True, date.fromisoformat(v)
    except ValueError:
        return False, None


def _good_month(m) -> bool:
    return isinstance(m, str) and bool(_MONTH_RE.fullmatch(m)) and int(m[:4]) >= 1


def _oracle_history(acct: dict | None) -> tuple[list[tuple[date, str]] | None, bool]:
    """(sorted [(date, status)] or None when unusable, same-date conflict?)."""
    raw = (acct or {}).get("status_history") if isinstance(acct, dict) else None
    if not isinstance(raw, list) or not raw:
        return None, False
    out = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            return None, False
        ok, d = _odate(e.get("effective_date"))
        st = e.get("status")
        if not ok or d is None or not isinstance(st, str) or st not in ORACLE_STATUSES:
            return None, False
        out.append((d, i, st))
    out.sort()
    seen: dict[date, set] = {}
    for d, _, st in out:
        seen.setdefault(d, set()).add(st)
    if any(len(v) > 1 for v in seen.values()):
        return None, True
    return [(d, st) for d, _, st in out], False


def status_findings(sor_account: dict | None, months: list[str]) -> dict:
    """{reasons, corrections, field_results} for the ACCOUNT_STATUS category (every disputed cycle).
    field_results: {month: {field: MATCH|MISMATCH|NO_DATA}}; corrections in the gold shape
    {month, field, reported, corrected} (corrected "" = blank the furnished date)."""
    out = {"reasons": [], "corrections": [], "field_results": {}, "policy_events": []}
    reasons = set()
    good = sorted({m for m in months or () if _good_month(m)})
    if not good or any(not _good_month(m) for m in months or ()):
        reasons.add("EVIDENCE_MISSING")
    acct = sor_account if isinstance(sor_account, dict) else None
    hist, same_day = _oracle_history(acct)
    if same_day:
        reasons.add("EVIDENCE_CONFLICT")
    rows_by_month: dict[str, list] = {}
    for c in (acct or {}).get("cycles") or ():
        if isinstance(c, dict):
            rows_by_month.setdefault(c.get("cycle_month"), []).append(c)
    corrections = []
    for m in good:
        res = {}
        rows = rows_by_month.get(m, [])
        if len(rows) > 1:
            reasons.add("EVIDENCE_CONFLICT")
        cyc = rows[0] if len(rows) == 1 else None
        cd_ok, cd = _odate(cyc.get("cycle_date")) if cyc else (False, None)
        if cd is None:
            cd_ok = False
        # status
        rep = cyc.get("reported_account_status") if cyc else None
        ours = None
        if hist is not None and cd_ok:
            for d, st in hist:
                if d <= cd:
                    ours = st
        if not (isinstance(rep, str) and rep in ORACLE_STATUSES) or ours is None:
            res["account_status"] = "NO_DATA"
        elif rep == ours:
            res["account_status"] = "MATCH"
        else:
            res["account_status"] = "MISMATCH"
            if rep in ORACLE_POLICY_HEAVY or ours in ORACLE_POLICY_HEAVY:
                reasons.add("EVIDENCE_CONFLICT")
            else:
                corrections.append({"month": m, "field": "account_status", "reported": rep, "corrected": ours})
        # dates
        for f in DATE_FIELDS:
            key = f"reported_{f}"
            if cyc is None or not cd_ok or key not in cyc or acct is None or f not in acct:
                res[f] = "NO_DATA"
                continue
            r_ok, r = _odate(cyc[key])
            s_ok, s = _odate(acct[f])
            if not (r_ok and s_ok):
                res[f] = "NO_DATA"
                continue
            if s is not None and s > cd:
                s = None
            if r == s:
                res[f] = "MATCH"
            elif r is not None and s is None and label_rules.at_least(label_rules.PM_2026_12_08):
                res[f] = "NO_DATA"                          # UX item 3: nothing in our record to compare against
                if f == "dofd":
                    reasons.add("EVIDENCE_CONFLICT")        # a furnished DOFD still goes to a supervisor with counsel
            else:
                res[f] = "MISMATCH"
                if f == "dofd":
                    reasons.add("EVIDENCE_CONFLICT")
                else:
                    corrections.append({"month": m, "field": f, "reported": _iso(r), "corrected": _iso(s) or ""})
        out["field_results"][m] = res
    if not good:
        out["field_results"][""] = {f: "NO_DATA" for f in FIELDS}
    if any(v == "NO_DATA" for r in out["field_results"].values() for v in r.values()):
        reasons.add("EVIDENCE_MISSING")
    # policy events: status changes inside the period, and any bankruptcy / settlement note
    if good and hist:
        lo = date(int(good[0][:4]), int(good[0][5:7]), 1)
        hi = date(int(good[-1][:4]), int(good[-1][5:7]), monthrange(int(good[-1][:4]), int(good[-1][5:7]))[1])
        prev = None
        for d, st in hist:
            changed = prev != st
            if changed and lo <= d <= hi and (st in ORACLE_EVENT_ON_ENTRY or (prev, st) in ORACLE_EVENT_PAIRS):
                out["policy_events"].append({"status": st, "date": d.isoformat()})
            prev = st
    for n in (acct or {}).get("notes") or ():
        if isinstance(n, dict) and n.get("type") in ORACLE_POLICY_NOTES:
            out["policy_events"].append({"note": n.get("type"), "date": n.get("start_date")})
    if out["policy_events"]:
        reasons.add("EVIDENCE_CONFLICT")
    out["corrections"] = corrections
    out["reasons"] = sorted(reasons)
    return out


def derive_status_gold(envelope: dict, sor_account: dict | None, intent: dict, seen_control_numbers: set) -> dict:
    """Full gold for an ACCOUNT_STATUS-only case under R-07 v2. Same keys as oracle.derive_gold plus
    `status` (field results per cycle, policy events)."""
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
    if set(intent["categories"]) != {"ACCOUNT_STATUS"} or code_cats != {"ACCOUNT_STATUS"}:
        raise ValueError("derive_status_gold handles ACCOUNT_STATUS-only cases; multi-category goes through derive_gold")
    claims = intent.get("claims", [])
    months = sorted(set(acdv.get("disputed_months", [])) | {m for c in claims for m in c.get("months", [])})
    out["disputed_months"] = months
    if not months:
        out.update(outcome="ESCALATED", escalation_reasons=reasons + ["MONTHS_UNDETERMINED"])
        return out
    sf = status_findings(sor_account, months)
    out["status"] = {"field_results": sf["field_results"], "policy_events": sf["policy_events"]}
    reasons += sf["reasons"]
    mismatch = any(v == "MISMATCH" for r in sf["field_results"].values() for v in r.values())
    if reasons:
        out.update(outcome="ESCALATED", escalation_reasons=reasons)
    elif mismatch:
        out.update(outcome="MODIFY", corrections=sf["corrections"])
    elif all(c["finding"] == "CONTRADICTED" for c in claims):
        out["outcome"] = "VERIFIED_AS_REPORTED"
    else:
        out.update(outcome="ESCALATED", escalation_reasons=["CLAIM_UNRESOLVED"])
    return out


# ------------------------------------------------------------------ standalone stratum builder
def build_status_cases(seed: int, per_scenario: int = 1, scenarios: list[str] | None = None) -> dict:
    """{'acdvs', 'accounts', 'labels', 'furnishing'} for the status stratum, in the generator's shapes.
    Deterministic (random.Random keyed by seed, scenario and index; no clock). Raises
    generator.IntentMismatch if the oracle disagrees with a scenario's declared intent."""
    from . import FIXTURE_SCHEMA_VERSION, GENERATOR_VERSION, furnishing
    from .generator import IntentMismatch, _base, _finalise_transactions, _render
    envs, accts, labels = [], [], []
    seen: set[str] = set()
    for name in scenarios or list(STATUS_SCENARIOS):
        cats, fn = STATUS_SCENARIOS[name]
        for i in range(per_scenario):
            rng = random.Random(f"{seed}:status:{name}:{i}")
            d = _base(rng, f"SYN-S{seed}-ST-{name}-{i:04d}", name, list(cats))
            d.acdv["dispute_codes"] = [rng.choice(tables.codes_for("ACCOUNT_STATUS"))]
            fn(d)
            add_identity_fields(d.account, rng, address=d.acdv["consumer"].get("address"))
            _finalise_transactions(d.account, d.rng)          # as generator.finish does
            acdv, claims = _render(d)
            for k, c in enumerate(claims, start=1):
                c["claim_id"] = f"C{k}"
            env = {"synthetic": True, "fixture_schema_version": FIXTURE_SCHEMA_VERSION,
                   "generator_version": GENERATOR_VERSION, "seed": seed, "case_id": d.case_id,
                   "fixture_meta": {"ingest_date": d.ingest_date.isoformat()}, "acdv": acdv}
            intent = {"categories": sorted(d.categories), "claims": claims}
            gold = derive_status_gold(env, d.account, intent, seen)
            seen.add(acdv["control_number"])
            label = {"synthetic": True, "case_id": d.case_id, "label_source": "generator_intent",
                     "generator_version": GENERATOR_VERSION, "scenario": name, "categories": intent["categories"],
                     "dispute_code_categories": ["ACCOUNT_STATUS"], "claims": claims, "gold": gold,
                     "suspicious_expected": d.suspicious_expected, "edge_tags": sorted(d.edge_tags),
                     "adversarial_tags": sorted(d.adversarial_tags), "other_tags": sorted(d.other_tags),
                     "twin_group": None, "repeat_of": None, "duplicate_of": None}
            exp_outcome, exp_reason = STATUS_EXPECTED[name]
            if gold["outcome"] != exp_outcome or (exp_reason and exp_reason not in gold["escalation_reasons"]):
                raise IntentMismatch(f"{d.case_id} {name}: oracle={gold['outcome']} {gold['escalation_reasons']} "
                                     f"intent={(exp_outcome, exp_reason)}")
            envs.append(env)
            accts.append(d.account)
            labels.append(label)
    furn = [add_furnished_status(r, a) for r, a in zip(furnishing.build(accts, envs, key=f"{seed}:status"), accts)]
    return {"acdvs": envs, "accounts": accts, "labels": labels, "furnishing": furn}
