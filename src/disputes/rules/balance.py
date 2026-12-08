"""R-61 balance investigation (category BALANCE). OWNER: rules agent. Pure and deterministic.

`check_balance` compares the reported current balance and amount past due at the reported cycle
with our system-of-record (SoR) cycle values, reconciles our cycle balance with the ledger, and maps
payment / payoff claims to ledger postings. It returns a CategoryCheck (contract:
`disputes.rules.categories`); `outcome.decide` turns it into the outcome.

Data (synthetic SoR, `synthgen.balance` writes it; integers in cents, never floats):
  cycle row      : cycle_month, cycle_date (YYYY-MM-DD), balance_cents, past_due_cents (our record),
                   reported_balance_cents, reported_past_due_cents (as furnished for that cycle).
  ledger posting : txn_id, posted_date (YYYY-MM-DD), type, amount_cents = SIGNED effect on the
                   balance (payments and credits negative, charges positive). Postings reach us
                   inside EV-CYCLE-<month>.content["ledger_transactions"] (posted that month).

Definitions (roadmap §4b R-61 and PM ruling (4), 2026-12-06):
  reported cycle      = the latest valid disputed month; its EV-CYCLE row carries both values.
  last agreed balance = our balance_cents at the LAST cycle before the earliest disputed month that
                        is in the supplied evidence (window = disputed months ±2). None, or an
                        unusable row -> EVIDENCE_MISSING R-61.NO_AGREED_BALANCE (no fallback to an
                        earlier cycle: the ruling names that cycle).
  ledger window       = postings with agreed cycle_date < posted_date <= reported cycle_date.
  reconciles          = ONE running chain from the agreed balance through EVERY disputed cycle (PM ruling
                        2026-12-08 (3)): for each disputed cycle m, agreed balance + sum(postings with
                        agreed cycle_date < posted_date <= m's cycle_date) == our m cycle balance,
                        EXACTLY (our own records; tolerance never applies here). Any cycle that differs
                        -> LEDGER_UNRECONCILED naming that cycle.
  no disputed month   = BALANCE-only case (PM ruling 2026-12-08 (1)): the pipeline passes the latest SoR
                        cycle on or before the ACDV date_received (`default_reported_month`) with
                        months_defaulted=True; the view says so. None such -> EVIDENCE_MISSING as before.

Rules (rule IDs recorded by decide() as RuleFirings):
  R-61.EVIDENCE_MISSING     any compared field NO_DATA (cycle missing, value missing or non-integer,
                            malformed disputed month)                          -> EVIDENCE_MISSING
  R-61.NO_AGREED_BALANCE    no usable last agreed balance                       -> EVIDENCE_MISSING
  R-61.LEDGER_INCOMPLETE    a calendar month between the agreed and reported cycles has no
                            EV-CYCLE (its postings were never retrieved)        -> EVIDENCE_MISSING
  R-61.LEDGER_MALFORMED     a posting with an unparseable date or non-integer amount, or one txn_id
                            with two different contents                         -> EVIDENCE_MISSING
  R-61.CYCLE_CONFLICT       several SoR rows for the agreed or reported cycle   -> EVIDENCE_CONFLICT
  R-61.LEDGER_UNRECONCILED  running ledger sum != our balance at any disputed cycle -> EVIDENCE_CONFLICT
  R-61.CLAIM_NO_POSTING     a payment/payoff claim with no matching credit posting -> CLAIM_UNRESOLVED
  R-61.MISMATCH             reported vs our record differs by more than tolerance; a Correction is
                            proposed ONLY when the ledger reconciles (AC-61.2/61.3). Otherwise the
                            escalation above already covers the MISMATCH row.
Invariants (AC-61.1, property-tested): every NO_DATA row comes with EVIDENCE_MISSING; every MISMATCH
row has a correction or an escalation; no correction unless the ledger reconciles.

Claims: domain.Claim carries no structured amount or date, so `parse_payment_claim` extracts them
deterministically from the located quote ("$1,234.56"; ISO, US numeric, "9 Sep 2026", "September 9,
2026", "Sep 9"). A claim is a payment claim only if it has a payment word and an amount, or a payoff
phrase. Matching posting: amount_cents < 0, |amount| equals a claimed amount (when one is stated),
posted on the claimed date up to `payment_lag_days` after it (config payment_claim_lag_days, default
POSTING_LAG_DAYS = 7: an UNVERIFIED placeholder, U60) (or in a claimed month when only months
are known). A payment claim with no amount, date or month cannot be mapped -> CLAIM_NO_POSTING.
Claim text is data: it is only regex-matched, never executed or used to choose a value.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from disputes.domain import Category, Claim, Correction, EscalationReason, Evidence, MonthResult
from disputes.rules.categories import CategoryCheck, CategoryFinding, FieldComparison
from disputes.rules.evidence import shift_month, valid_month

RULE_PREFIX = "R-61"
POSTING_LAG_DAYS = 7          # default of config payment_claim_lag_days: a payment sent on day D may post up to
                              # D+7. UNVERIFIED placeholder (U60), not an industry or regulatory figure.
FOLD_AFTER = 8                # UX-61.5
FIELDS = ("current_balance", "amount_past_due")
_SOURCE = {"current_balance": ("reported_balance_cents", "balance_cents"),
           "amount_past_due": ("reported_past_due_cents", "past_due_cents")}
FIELD_LABELS = {"current_balance": "Current balance", "amount_past_due": "Amount past due"}
TYPE_LABELS = {"PAYMENT": "Payment", "PAYOFF": "Payoff payment", "PURCHASE": "Purchase",
               "INTEREST": "Interest", "LATE_FEE": "Late fee", "FEE": "Fee", "CREDIT": "Credit",
               "REVERSAL": "Reversal"}
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

__all__ = ["check_balance", "parse_payment_claim", "money", "export_lines", "RULE_PREFIX", "default_reported_month"]


# ------------------------------------------------------------------ formatting helpers
def money(cents: int | None, signed: bool = False) -> str:
    """12345 -> "$123.45"; signed: "+$1.00" / "−$1.00" (U+2212) / "$0.00"."""
    if cents is None:
        return "—"
    s = f"${abs(cents) // 100:,}.{abs(cents) % 100:02d}"
    if cents < 0:
        return "−" + s
    return ("+" + s) if signed and cents > 0 else s


def _day(d: date | None) -> str:
    return f"{d.day} {_MON[d.month - 1]} {d.year}" if d else "—"


def _month_label(m: str) -> str:
    return f"{_MON[int(m[5:7]) - 1]} {m[:4]}" if valid_month(m) else m


def _cents(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _date(v) -> date | None:
    if not isinstance(v, str):
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def _months_between(a: str, b: str) -> list[str]:
    """Calendar months a..b inclusive (a <= b, both valid)."""
    out, m = [], a
    while m <= b:
        out.append(m)
        m = shift_month(m, 1)
    return out


def default_reported_month(cycles, date_received) -> str | None:
    """PM ruling 2026-12-08 (1): for a BALANCE-only ACDV that names no month, the reported cycle is the latest SoR
    cycle whose cycle_date is on or before the ACDV date_received. Rows with an unreadable month or date are
    skipped; None when no such cycle exists (the caller then escalates as before)."""
    recv = date_received if isinstance(date_received, date) else _date(date_received)
    if recv is None:
        return None
    best = None
    for c in cycles or ():
        if not isinstance(c, dict):
            continue
        m, cd = c.get("cycle_month"), _date(c.get("cycle_date"))
        if valid_month(m) and cd is not None and cd <= recv and (best is None or m > best):
            best = m
    return best


# ------------------------------------------------------------------ claim parsing (deterministic)
_AMOUNT = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?(?!\d)")
_PAYOFF = re.compile(r"\b(paid\s+(?:it|this|the\s+(?:account|balance|loan|card))?\s*off|paid\s+in\s+full|pay-?off|"
                     r"paid\s+the\s+(?:full\s+|whole\s+|entire\s+)?balance)\b", re.I)
_PAYWORD = re.compile(r"\b(paid|pay|payment|payments|sent|remitted|transferred)\b", re.I)
_MONTHS_RE = ("jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
              "sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
_ISO_D = re.compile(r"\b((?:19|20)\d\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
_US_D = re.compile(r"\b(0?[1-9]|1[0-2])/(0?[1-9]|[12]\d|3[01])/((?:19|20)\d\d)\b")
_DMY = re.compile(rf"\b(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\s+({_MONTHS_RE})\.?,?(?:\s+((?:19|20)\d\d))?\b", re.I)
_MDY = re.compile(rf"\b({_MONTHS_RE})\.?\s+(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\b(?:,?\s+((?:19|20)\d\d))?", re.I)


def _mon_no(word: str) -> int:
    return [m.lower() for m in _MON].index(word[:3].lower()) + 1


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _dates(text: str, ref: date | None) -> list[date]:
    """Explicit dates in the text. A day-month with no year takes the year of `ref` (the reported cycle
    date), or the year before when that would put it more than 62 days after `ref`."""
    found: list[tuple[int, date]] = []
    taken: list[tuple[int, int]] = []

    def add(mt, d):
        if d is None or any(s < mt.end() and mt.start() < e for s, e in taken):
            return
        taken.append((mt.start(), mt.end()))
        found.append((mt.start(), d))

    def infer(m: int, d: int, y: str | None) -> date | None:
        if y:
            return _mk(int(y), m, d)
        if ref is None:
            return None
        cand = _mk(ref.year, m, d)
        if cand and cand > ref + timedelta(days=62):
            cand = _mk(ref.year - 1, m, d)
        return cand

    for mt in _ISO_D.finditer(text):
        add(mt, _mk(int(mt[1]), int(mt[2]), int(mt[3])))
    for mt in _US_D.finditer(text):
        add(mt, _mk(int(mt[3]), int(mt[1]), int(mt[2])))
    for mt in _DMY.finditer(text):
        add(mt, infer(_mon_no(mt[2]), int(mt[1]), mt[3]))
    for mt in _MDY.finditer(text):
        add(mt, infer(_mon_no(mt[1]), int(mt[2]), mt[3]))
    return [d for _, d in sorted(found, key=lambda x: x[0])]


def parse_payment_claim(text: str, *, ref: date | None = None) -> dict | None:
    """{"kind": "PAYOFF"|"PAYMENT", "amounts_cents": [...], "dates": [iso...]} or None (not a payment claim)."""
    if not isinstance(text, str) or not text.strip():
        return None
    amounts = [int(a.replace(",", "")) * 100 + int(c or 0) for a, c in _AMOUNT.findall(text)]
    payoff = bool(_PAYOFF.search(text))
    if not payoff and not (_PAYWORD.search(text) and amounts):
        return None
    return {"kind": "PAYOFF" if payoff else "PAYMENT", "amounts_cents": amounts,
            "dates": [d.isoformat() for d in _dates(text, ref)]}


# ------------------------------------------------------------------ ledger
def _collect_postings(evidence: list[Evidence]) -> tuple[list[dict], list[str]]:
    """Every posting carried by any EV-CYCLE item, deduplicated by txn_id; problems for malformed ones."""
    seen: dict[str, dict] = {}
    out, problems = [], []
    for e in sorted((e for e in evidence if e.evidence_id.startswith("EV-CYCLE-")), key=lambda e: e.evidence_id):
        for t in (e.content or {}).get("ledger_transactions") or ():
            if not isinstance(t, dict):
                problems.append(f"non-object posting in {e.evidence_id}")
                continue
            tid = t.get("txn_id")
            key = tid if isinstance(tid, str) and tid else f"{e.evidence_id}#{len(out)}"
            if key in seen:
                if seen[key]["raw"] != t:
                    problems.append(f"{key} appears twice with different content")
                continue
            p = {"txn_id": key, "posted": _date(t.get("posted_date")), "posted_date": t.get("posted_date"),
                 "type": str(t.get("type") or ""), "amount_cents": _cents(t.get("amount_cents")),
                 "evidence_id": e.evidence_id, "raw": t}
            if p["posted"] is None or p["amount_cents"] is None:
                problems.append(f"{key} has an unreadable date or amount")
            seen[key] = p
            out.append(p)
    out.sort(key=lambda p: (p["posted"] or date.min, p["txn_id"]))
    return out, problems


def _cycle(by_id: dict, month: str) -> tuple[dict | None, Evidence | None, bool]:
    """(row, evidence, conflicting)."""
    ev = by_id.get(f"EV-CYCLE-{month}")
    if ev is None:
        return None, None, False
    c = ev.content or {}
    if c.get("conflicting_rows"):
        return None, ev, True
    return c, ev, False


# ------------------------------------------------------------------ the check
def check_balance(*, months: list[str], evidence: list[Evidence], claims: list[Claim],
                  tolerance_cents: int = 0, payment_lag_days: int = POSTING_LAG_DAYS,
                  months_defaulted: bool = False) -> CategoryCheck:
    tol = tolerance_cents if isinstance(tolerance_cents, int) and not isinstance(tolerance_cents, bool) \
        and tolerance_cents >= 0 else 0
    lag = payment_lag_days if isinstance(payment_lag_days, int) and not isinstance(payment_lag_days, bool) \
        and payment_lag_days >= 0 else POSTING_LAG_DAYS
    by_id = {e.evidence_id: e for e in evidence}
    good = sorted({m for m in months or () if valid_month(m)})
    bad = sorted({m for m in months or () if not valid_month(m)}, key=str)
    esc: list[CategoryFinding] = []
    missing_details: list[str] = []
    if bad:
        missing_details.append(f"disputed month(s) not readable: {', '.join(map(str, bad))}")

    rep_month = good[-1] if good else ""
    rep, rep_ev, rep_conflict = _cycle(by_id, rep_month) if good else (None, None, False)
    rep_date = _date((rep or {}).get("cycle_date"))
    if rep_conflict:
        esc.append(CategoryFinding(EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.CYCLE_CONFLICT",
                                   (rep_ev.evidence_id,), f"several system-of-record rows for the {rep_month} cycle"))

    # ---- last agreed balance (PM ruling 4)
    agreed = agreed_ev = None
    agreed_month = ""
    if good:
        earliest = good[0]
        before = sorted(m for m in (shift_month(earliest, -k) for k in range(1, 3)) if f"EV-CYCLE-{m}" in by_id)
        if before:
            agreed_month = before[-1]
            row, agreed_ev, conflict = _cycle(by_id, agreed_month)
            if conflict:
                esc.append(CategoryFinding(EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.CYCLE_CONFLICT",
                                           (agreed_ev.evidence_id,), f"several system-of-record rows for the {agreed_month} cycle"))
            elif row is not None and _cents(row.get("balance_cents")) is not None and _date(row.get("cycle_date")):
                agreed = {"cycle_month": agreed_month, "cycle_date": _date(row["cycle_date"]),
                          "balance_cents": row["balance_cents"], "evidence_id": agreed_ev.evidence_id}
    if agreed is None and not (agreed_ev is not None and agreed_ev.content.get("conflicting_rows")):
        cite = (agreed_ev.evidence_id,) if agreed_ev else (("EV-ACCOUNT",) if "EV-ACCOUNT" in by_id else ())
        esc.append(CategoryFinding(EscalationReason.EVIDENCE_MISSING, f"{RULE_PREFIX}.NO_AGREED_BALANCE", cite,
                                   "no cycle before the disputed period, so there is no agreed starting balance"
                                   if agreed_ev is None else f"the {agreed_month} cycle has no usable balance or date"))

    # ---- ledger window and reconciliation
    postings, ledger_problems = _collect_postings(evidence)
    window: list[dict] = []
    ledger_sum = None
    reconciled: bool | None = None
    unreconciled: list[dict] = []
    record_bal = _cents((rep or {}).get("balance_cents"))
    if agreed is not None and rep is not None and rep_date is not None:
        gaps = [m for m in _months_between(agreed["cycle_month"], rep_month) if f"EV-CYCLE-{m}" not in by_id]
        bad_in_play = [p for p in postings if p["posted"] is None or p["amount_cents"] is None]
        if gaps:
            esc.append(CategoryFinding(EscalationReason.EVIDENCE_MISSING, f"{RULE_PREFIX}.LEDGER_INCOMPLETE",
                                       (agreed["evidence_id"], rep_ev.evidence_id),
                                       f"no ledger records retrieved for {', '.join(gaps)}"))
        elif ledger_problems or bad_in_play:
            esc.append(CategoryFinding(EscalationReason.EVIDENCE_MISSING, f"{RULE_PREFIX}.LEDGER_MALFORMED",
                                       tuple(sorted({p["evidence_id"] for p in bad_in_play})) or (rep_ev.evidence_id,),
                                       "; ".join(ledger_problems) or "unreadable posting"))
        else:
            window = [p for p in postings if agreed["cycle_date"] < p["posted"] <= rep_date]
            ledger_sum = agreed["balance_cents"] + sum(p["amount_cents"] for p in window)
            # PM ruling 2026-12-08 (3): one running chain, checked at EVERY disputed cycle (the reported one last).
            unusable = False
            for m in good:
                row, ev_m, conflict_m = (rep, rep_ev, False) if m == rep_month else _cycle(by_id, m)
                if conflict_m:
                    esc.append(CategoryFinding(EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.CYCLE_CONFLICT",
                                               (ev_m.evidence_id,), f"several system-of-record rows for the {m} cycle"))
                    unusable = True
                    continue
                cd_m, bal_m = _date((row or {}).get("cycle_date")), _cents((row or {}).get("balance_cents"))
                if row is None or cd_m is None or bal_m is None:
                    if m != rep_month:        # the reported cycle's own NO_DATA is covered by the field rows
                        missing_details.append(f"balance or cycle date at {m} (ledger checkpoint)")
                    unusable = True
                    continue
                run_m = agreed["balance_cents"] + sum(p["amount_cents"] for p in postings
                                                      if agreed["cycle_date"] < p["posted"] <= cd_m)
                if run_m != bal_m:
                    win_m = [p for p in postings if agreed["cycle_date"] < p["posted"] <= cd_m]
                    unreconciled.append({"cycle_month": m, "label": _month_label(m), "ledger_sum_cents": run_m,
                                         "record_cents": bal_m, "diff_cents": run_m - bal_m,
                                         "evidence_id": ev_m.evidence_id})
                    cites = tuple(dict.fromkeys([agreed["evidence_id"], *(p["evidence_id"] for p in win_m),
                                                 ev_m.evidence_id]))
                    esc.append(CategoryFinding(
                        EscalationReason.EVIDENCE_CONFLICT, f"{RULE_PREFIX}.LEDGER_UNRECONCILED", cites,
                        f"{m} cycle: ledger sum {run_m} cents vs our cycle balance {bal_m} cents "
                        f"(difference {run_m - bal_m}); our own records disagree, a supervisor decides"))
            reconciled = False if unreconciled else (None if unusable else True)

    # ---- field rows
    rows: list[FieldComparison] = []
    corrections: list[Correction] = []
    explain: list[dict] = []
    field_view: dict[str, dict] = {}
    for f in FIELDS:
        rk, sk = _SOURCE[f]
        reported = _cents((rep or {}).get(rk))
        record = _cents((rep or {}).get(sk))
        if reported is None or record is None:
            res = MonthResult.NO_DATA
        else:
            res = MonthResult.MATCH if abs(reported - record) <= tol else MonthResult.MISMATCH
        cites: list[str] = [rep_ev.evidence_id] if rep_ev else (["EV-ACCOUNT"] if "EV-ACCOUNT" in by_id else [])
        detail = ""
        if f == "current_balance" and res == MonthResult.MISMATCH and reconciled:
            explain = _explaining_postings(window, reported - record)
            if agreed:
                cites.insert(0, agreed["evidence_id"])
            cites += [p["evidence_id"] for p in (explain or window)]
            detail = "postings " + ", ".join(p["txn_id"] for p in (explain or window)) if (explain or window) else ""
        cites = list(dict.fromkeys(cites))
        rows.append(FieldComparison(Category.BALANCE, f, rep_month, None if reported is None else str(reported),
                                    None if record is None else str(record), res, tuple(cites), detail))
        if res == MonthResult.NO_DATA:
            missing_details.append(f"{f} at {rep_month or 'the reported cycle'}")
        if res == MonthResult.MISMATCH and reconciled is True:
            corrections.append(Correction(rep_month, f, str(reported), str(record)))
        field_view[f] = {"label": FIELD_LABELS[f], "reported_cents": reported, "record_cents": record,
                         "diff_cents": None if reported is None or record is None else reported - record,
                         "result": res.value, "evidence_ids": cites}
    if missing_details:
        cite = tuple(dict.fromkeys(i for r in rows if r.result == MonthResult.NO_DATA for i in r.evidence_ids))
        esc.append(CategoryFinding(EscalationReason.EVIDENCE_MISSING, f"{RULE_PREFIX}.EVIDENCE_MISSING", cite,
                                   "no record for " + "; ".join(missing_details)))

    # ---- claims (AC-61.4)
    claim_view = []
    for c in claims or ():
        parsed = parse_payment_claim(c.quote or c.text, ref=rep_date) or \
            (parse_payment_claim(c.text, ref=rep_date) if c.quote and c.text != c.quote else None)
        if parsed is None:
            continue
        matched = _match_claim(parsed, tuple(c.months or ()), postings, lag)
        cv = {"claim_id": c.claim_id, "quote": c.quote or c.text, "source_id": c.source_id, "kind": parsed["kind"],
              "amounts_cents": parsed["amounts_cents"], "dates": parsed["dates"],
              "matched_txn_ids": [p["txn_id"] for p in matched],
              "matched_evidence_ids": sorted({p["evidence_id"] for p in matched}),
              "in_window": bool(set(p["txn_id"] for p in matched) & {p["txn_id"] for p in window}),
              "label": _claim_label(parsed),
              "lag_words": f"within {lag} days (placeholder)" if parsed["dates"] else ""}
        claim_view.append(cv)
        if not matched:
            esc.append(CategoryFinding(EscalationReason.CLAIM_UNRESOLVED, f"{RULE_PREFIX}.CLAIM_NO_POSTING",
                                       tuple(sorted({p["evidence_id"] for p in postings})),
                                       f"claim {c.claim_id}: no posting found for the claimed {cv['label']}"))

    view = _view(rep_month=rep_month, rep_date=rep_date, rep_ev=rep_ev, agreed=agreed, window=window,
                 ledger_sum=ledger_sum, reconciled=reconciled, fields=field_view, claims=claim_view,
                 explain=explain, tol=tol, escalations=esc, corrections=corrections, unreconciled=unreconciled,
                 lag=lag, months_defaulted=months_defaulted and bool(good))
    return CategoryCheck(Category.BALANCE, tuple(rows), tuple(esc), tuple(corrections), view)


def _explaining_postings(window: list[dict], diff: int) -> list[dict]:
    """Postings whose amounts account for the reported-vs-record difference (reported - record = diff):
    a single posting of exactly -diff, else none (the whole window is cited)."""
    hits = [p for p in window if p["amount_cents"] == -diff]
    return hits[-1:] if hits else []


def _match_claim(parsed: dict, claim_months: tuple[str, ...], postings: list[dict],
                 lag: int = POSTING_LAG_DAYS) -> list[dict]:
    amounts = set(parsed["amounts_cents"])
    dates = [date.fromisoformat(d) for d in parsed["dates"]]
    months = {m for m in claim_months if valid_month(m)}
    if not amounts and not dates and not months:
        return []                       # nothing to anchor on: a human maps it
    out = []
    for p in postings:
        if p["amount_cents"] is None or p["posted"] is None or p["amount_cents"] >= 0:
            continue
        if amounts and -p["amount_cents"] not in amounts:
            continue
        if dates:
            if not any(d <= p["posted"] <= d + timedelta(days=lag) for d in dates):
                continue
        elif months and p["posted"].isoformat()[:7] not in months:
            continue
        out.append(p)
    return out


def _claim_label(parsed: dict) -> str:
    what = "payoff" if parsed["kind"] == "PAYOFF" else "payment"
    bits = [what]
    if parsed["amounts_cents"]:
        bits.append("of " + " / ".join(money(a) for a in parsed["amounts_cents"]))
    if parsed["dates"]:
        bits.append("on " + " / ".join(_day(date.fromisoformat(d)) for d in parsed["dates"]))
    return " ".join(bits)


# ------------------------------------------------------------------ view (UX-61.1..61.7)
def _view(*, rep_month, rep_date, rep_ev, agreed, window, ledger_sum, reconciled, fields, claims, explain, tol,
          escalations, corrections, unreconciled=(), lag=POSTING_LAG_DAYS, months_defaulted=False) -> dict:
    bal, pd = fields["current_balance"], fields["amount_past_due"]
    claimed_ids = {t for c in claims for t in c["matched_txn_ids"]}
    cited_ids = {p["txn_id"] for p in explain}
    rule_ids = sorted({e.rule_id for e in escalations})
    no_agreed = f"{RULE_PREFIX}.NO_AGREED_BALANCE" in rule_ids

    postings = [{"txn_id": p["txn_id"], "posted_date": p["posted_date"], "type": p["type"],
                 "label": f"{TYPE_LABELS.get(p['type'], p['type'].replace('_', ' ').capitalize() or 'Posting')}, "
                          f"{_day(p['posted'])}",
                 "amount_cents": p["amount_cents"], "amount": money(p["amount_cents"]),
                 "source": f"Ledger {p['txn_id']}", "evidence_ids": [p["evidence_id"]],
                 "claimed": p["txn_id"] in claimed_ids, "cited": p["txn_id"] in cited_ids,
                 "claim_lag_words": next((c["lag_words"] for c in claims if p["txn_id"] in c["matched_txn_ids"]
                                          and c["lag_words"]), "")} for p in window]
    fold = len(postings) > FOLD_AFTER
    if fold:
        keep = [p for p in postings if p["claimed"] or p["cited"]]
        room = max(0, FOLD_AFTER - len(keep))
        others = [p for p in postings if not (p["claimed"] or p["cited"])]
        shown_ids = {p["txn_id"] for p in keep} | {p["txn_id"] for p in others[:room]}
        shown = [p for p in postings if p["txn_id"] in shown_ids]
        folded = [p for p in postings if p["txn_id"] not in shown_ids]
    else:
        shown, folded = postings, []

    rep_day = _day(rep_date)
    unmatched = [c for c in claims if not c["matched_txn_ids"]]
    unrec = [{**u, "ledger_sum": money(u["ledger_sum_cents"]), "record": money(u["record_cents"]),
              "diff": money(u["diff_cents"], signed=True)} for u in unreconciled]
    headline = _headline(bal=bal, rep_day=rep_day, reconciled=reconciled, ledger_sum=ledger_sum,
                         no_agreed=no_agreed, explain=explain, corrections=corrections, unreconciled=unrec,
                         rep_month=rep_month)
    months_note = (f"No disputed month was named: the latest reported cycle on or before the date received "
                   f"({_month_label(rep_month)}) is used as the reported cycle." if months_defaulted else "")
    if months_note:
        headline = months_note + " " + headline
    table = []
    if agreed and not no_agreed:
        table.append({"kind": "start", "label": f"Last agreed balance, {_day(agreed['cycle_date'])} cycle",
                      "amount": money(agreed["balance_cents"]), "amount_cents": agreed["balance_cents"],
                      "source": f"{_month_label(agreed['cycle_month'])} cycle", "evidence_ids": [agreed["evidence_id"]]})
    view = {
        "category": "BALANCE", "rules_prefix": RULE_PREFIX, "reported_month": rep_month,
        "reported_month_label": _month_label(rep_month) if rep_month else "the reported",
        "months_defaulted": bool(months_note), "months_note": months_note,
        "unreconciled_cycles": unrec,
        "payment_lag_days": lag, "payment_lag_note": f"within {lag} days (placeholder)",
        "reported_cycle_date": rep_date.isoformat() if rep_date else None, "reported_day": rep_day,
        "headline": headline, "no_agreed_balance": no_agreed,
        "agreed": None if not agreed else {"cycle_month": agreed["cycle_month"],
                                           "cycle_date": agreed["cycle_date"].isoformat(),
                                           "balance_cents": agreed["balance_cents"],
                                           "evidence_id": agreed["evidence_id"]},
        "postings": postings, "postings_shown": shown, "postings_folded": folded, "fold": fold,
        "folded_count": len(folded),
        "ledger_sum_cents": ledger_sum, "ledger_sum": money(ledger_sum),
        "record_cents": bal["record_cents"], "record": money(bal["record_cents"]),
        "record_evidence_ids": [rep_ev.evidence_id] if rep_ev else [],
        "ledger_diff_cents": None if ledger_sum is None or bal["record_cents"] is None else ledger_sum - bal["record_cents"],
        "reconciled": reconciled,
        "ledger_diff": money(None if ledger_sum is None or bal["record_cents"] is None
                             else ledger_sum - bal["record_cents"], signed=True),
        "reported_cents": bal["reported_cents"], "reported": money(bal["reported_cents"]),
        "diff_cents": bal["diff_cents"], "diff": money(bal["diff_cents"], signed=True),
        "balance_result": bal["result"],
        "past_due": {**pd, "reported": money(pd["reported_cents"]), "record": money(pd["record_cents"]),
                     "diff": money(pd["diff_cents"], signed=True)},
        "claims": claims, "unmatched_claims": unmatched,
        "tolerance_cents": tol,
        "tolerance_note": f"Differences under {money(tol + 1) if tol else ''} are treated as equal (tenant setting)."
        if tol else "",
        "correction_proposed": bool(corrections),
        "rule_ids": rule_ids,
        "table_head": table,
    }
    view["ledger_status"] = ("reconciles" if reconciled else "our records disagree" if reconciled is False
                             else "not checked")
    view["diff_status"] = {"MATCH": "matches" if not bal["diff_cents"] else "within tolerance",
                           "MISMATCH": "differs", "NO_DATA": "no record"}[bal["result"]]
    view["past_due"]["status"] = {"MATCH": "matches" if not pd["diff_cents"] else "within tolerance",
                                  "MISMATCH": "differs", "NO_DATA": "no record"}[pd["result"]]
    return view


def _headline(*, bal, rep_day, reconciled, ledger_sum, no_agreed, explain, corrections, unreconciled=(),
              rep_month="") -> str:
    """UX-61.1. Never uses correction wording unless a correction is actually proposed (UX-61.3)."""
    rep, rec = bal["reported_cents"], bal["record_cents"]
    parts = [f"Reported {money(rep)} on {rep_day}." if rep is not None else f"No reported balance on record for {rep_day}.",
             f"Our record {money(rec)}." if rec is not None else "No balance in our cycle record."]
    if no_agreed:
        parts.append("No cycle before the disputed period, so there is no agreed starting balance. "
                     "Escalated: a record we need is missing.")
        return " ".join(parts)
    if reconciled is True:
        parts.append("Ledger reconciles to our record.")
    elif reconciled is False:
        bad = [u for u in unreconciled if u["cycle_month"] != rep_month]
        at_rep = next((u for u in unreconciled if u["cycle_month"] == rep_month), None)
        bits = [f"{u['label']} cycle ({u['diff']})" for u in bad] + \
               ([f"{at_rep['label']} cycle ({at_rep['diff']})"] if at_rep else [])
        where = ", ".join(bits) if bits else (f"({money(ledger_sum - rec, signed=True)})" if rec is not None else "")
        parts.append(f"Ledger does not reconcile to our record at the {where}: "
                     "our records disagree; a supervisor decides." if bits else
                     f"Ledger does not reconcile to our record {where}: our records disagree; a supervisor decides.")
    else:
        parts.append("Ledger not reconciled: a record we need is missing.")
    if rep is not None and rec is not None:
        if rep == rec:
            parts.append("No difference.")
        elif any(c.field == "current_balance" for c in corrections):
            why = ""
            if explain:
                p = explain[0]
                why = (f" ({TYPE_LABELS.get(p['type'], p['type']).lower()} of {_day(p['posted'])} "
                       f"missing from the reported balance)")
            parts.append(f"Difference to correct: {money(abs(rep - rec))}{why}.")
        elif bal["result"] == "MATCH":
            parts.append(f"Difference {money(abs(rep - rec))}, within tolerance.")
        else:
            parts.append(f"Difference: {money(abs(rep - rec))}.")
    return " ".join(parts)


def export_lines(view: dict) -> list[str]:
    """Plain-text Balance section (UX-61.6) for exports that are not HTML: same rows, same order,
    evidence IDs per row. The HTML export uses templates/_balance_export.html."""
    if not view:
        return []
    out = ["Balance", view["headline"]]
    if view["no_agreed_balance"]:
        out.append(f"Reported (for reference) | {view['reported']} | {', '.join(view['record_evidence_ids'])}")
        out.append(f"Our cycle record (for reference) | {view['record']} | {', '.join(view['record_evidence_ids'])}")
    else:
        for r in view["table_head"]:
            out.append(f"{r['label']} | {r['amount']} | {', '.join(r['evidence_ids'])}")
        for p in view["postings"]:
            flag = (" | matches the consumer's claim" + (f", {p['claim_lag_words']}" if p.get("claim_lag_words") else "")
                    if p["claimed"] else "")
            out.append(f"{p['label']} | {p['amount']} | {p['source']} {', '.join(p['evidence_ids'])}{flag}")
        for c in view["unmatched_claims"]:
            lag = f", {c['lag_words']}" if c.get("lag_words") else ""
            out.append(f"No posting found for the claimed {c['label']}{lag} | | claim {c['claim_id']}")
        out.append(f"Ledger sum at {view['reported_day']} | {view['ledger_sum']} |")
        out.append(f"Our cycle record, {view['reported_day']} | {view['record']} | {', '.join(view['record_evidence_ids'])}")
        out.append(f"Ledger vs our record | {view['ledger_diff']} · {view['ledger_status']} |")
        for u in view.get("unreconciled_cycles") or ():
            if u["cycle_month"] != view["reported_month"]:
                out.append(f"Ledger vs our record, {u['label']} cycle | {u['diff']} · our records disagree "
                           f"(ledger {u['ledger_sum']}, our record {u['record']}) | {u['evidence_id']}")
        out.append(f"Reported | {view['reported']} | {', '.join(view['record_evidence_ids'])}")
        out.append(f"Reported vs our record | {view['diff']} · {view['diff_status']} |")
    pdv = view["past_due"]
    out.append(f"Amount past due: reported {pdv['reported']}, our record {pdv['record']}, "
               f"difference {pdv['diff']} · {pdv['status']} | {', '.join(pdv['evidence_ids'])}")
    if view["tolerance_note"]:
        out.append(view["tolerance_note"])
    return out
