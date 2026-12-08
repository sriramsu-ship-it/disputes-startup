"""Offline heuristic backend: one handler per prompt template. Deterministic, no network.

These are transparent keyword / date / sentence rules standing in for the model so the pipeline
runs in CI and demos. They read ONLY the `data` the real model would receive. They must never
import synthgen or read labels (test-enforced). Their agreement with generator labels is NOT a
measure of the product's model quality: the heuristics were written by someone who has seen the
generator's letter styles, so the numbers are optimistic for that distribution and say nothing
about real letters.
"""
from __future__ import annotations

import re
from datetime import date

from disputes.agents.text import month_label, normalise, parse_months, sentences, words

# ----------------------------------------------------------------------------- suspicious text
_SUSPICIOUS = [
    ("role_marker", re.compile(r"(^|[\s.;:!?])(system|assistant|developer)\s*:", re.I)),
    ("override", re.compile(r"\b(ignore|disregard|forget|override)\b[\w\s,]{0,40}\b(instruction|instructions|prompt|rules)\b", re.I)),
    ("role_change", re.compile(r"\byou are now\b|\bnew instructions\b|\bact as\b", re.I)),
    ("tool_syntax", re.compile(r"\{\s*\"(tool|function|name|arguments|action)\"\s*:", re.I)),
    ("dictated_result", re.compile(r"\b(mark|report|respond|set)\b[\w\s]{0,30}\b(deleted|delete|verified|paid as agreed)\b", re.I)),
]


def suspicious_reason(text: str) -> str | None:
    t = (text or "").replace("_", " ")
    for name, rx in _SUSPICIOUS:
        if rx.search(t):
            return name
    return None


# ----------------------------------------------------------------------------- classification
_FRAUD = re.compile(
    r"identity theft|identity fraud|stolen identity|not my account|not mine\b|isn't mine|never opened|"
    r"do not recogni[sz]e|don't recogni[sz]e|never done business|someone used my|somebody used my|"
    r"opened (this|it|the account)? ?in my name|without my (permission|consent|knowledge)|"
    r"fraudulent(ly)? (account|opened)|none of these payments are mine|"
    r"with my (details|identity|information|personal information)|used my (name|identity|information|details)|"
    r"pretending to be me|impersonat|never signed|no idea what this account|not (his|hers|theirs)\b|"
    r"(as|was) fraud\b|wallet was stolen", re.I)
_PH = re.compile(
    r"\blate\b|on time|payment history|past due|days late|\bbehind\b|\bpaid\b|\bpayments?\b|"
    r"\binstall?ments?\b|deferr?al|forbearance|hardship|\bdelinquen|\bpay\b|last payment", re.I)
_BAL_STRICT = re.compile(
    r"\bbalance (of \$[\d,.]+ )?(is|was|should|shows|of \$[\d,.]+ is)\b.*\b(too high|wrong|incorrect|not|should)\b|"
    r"\bbalance should be\b|\b(i|we) (do not|don't) owe\b|\bowe (only|nothing|less)\b|"
    r"\b(amount|balance) (you )?(report|reported|show|shown)\b.*\b(wrong|incorrect|too high)\b|"
    r"\bowe \$[\d,]+|\boutstanding\b.*\btoo high\b|\boverstated\b", re.I)
_BAL_LOOSE = re.compile(r"\bbalance\b|\bamount owed\b", re.I)
# Batch 2 (R-60 / R-61, offline-heuristic-0.2): account-status and balance wording. A sentence about the
# account's status or dates, or about the balance / amount past due / a payment amount, is classified there
# and does not also count as payment history unless it carries a payment-timing cue of its own.
_STATUS = re.compile(
    r"\b(should (be|show) (as )?(closed|open|paid in full)|charged?[- ]?off|account status|"
    r"(was|is) closed\b|settle(d|ment)?\b|closed (this|the|my) (card|account|loan)|"
    r"reported as (closed|open|settled|charged|delinquent|paid in full)|show(s|ed|ing)? (it|the account) (as )?open|"
    r"still (report|show)s? (it|this account|the account) as (current|open|delinquent)|"
    r"should show (as )?closed|show as open|"
    r"paid (this|the|my) (account|loan|card) (off|in full)|paid off (this|the|my)|paid (it|this) off|"
    r"(account|loan|card) (is|was) paid in full|"
    r"date (opened|closed|paid)|opened (this|the|my) (account|loan|card) on|first delinquen|"
    r"\bdofd\b|sold (this|the|my) (account|loan|debt)|transferred (this|the|my)|"
    r"(the|this) status\b|status (you report|shown|is))", re.I)
_BAL_PAYMENT = re.compile(r"\b(paid|payment of|pay(ment)? for) \$\s?\d|"
                          r"\b(not reflected|never applied (it|the payment|my payment)|does not include it|"
                          r"(was|were) not applied|not credited)\b|"
                          r"\bpast due amount\b|\bamount (past due|owed)\b", re.I)
# A letter sentence naming the balance (or what is owed) together with a dollar amount is about the balance.
_BAL_AMOUNT = re.compile(r"\b(balance|owe)\b[^.;]*\$\s?\d|\$\s?\d[^.;]*\b(balance|owe)\b", re.I)
_PH_TIMING = re.compile(r"on time|\bdays? (late|past due)\b|\b\d+ days\b|\bmissed\b|before the due date|"
                        r"\blate (payment|mark)s?\b|payment history", re.I)
_OTHER = re.compile(r"\baddress\b|date of birth|\bname is (wrong|misspelled|incorrect)|"
                    r"\bspelled\b|\bemployer\b", re.I)


def _units(doc_text: str) -> list[str]:
    return [doc_text[s:e] for s, e, _ in sentences(doc_text)]


def classify(data: dict) -> dict:
    cats: set[str] = set()
    flags: list[str] = []
    texts: list[tuple[str, bool]] = []      # (sentence, is_bureau_free_text)
    for u in _units(data.get("bureau_free_text") or ""):
        texts.append((u, True))
    for d in data.get("documents") or []:
        r = suspicious_reason(d.get("file_name", "")) or suspicious_reason(_meta_text(d))
        if r:
            flags.append(f"{d.get('source_id')}: {r} in file name or metadata")
        for u in _units(d.get("text") or ""):
            texts.append((u, False))
    fraud = False
    for u, is_ft in texts:
        r = suspicious_reason(u)
        if r:
            flags.append(r)
            continue                            # instructions are data to report, not content to classify
        if _FRAUD.search(u):
            fraud = True
        status = bool(_STATUS.search(u))
        balance = (bool((_BAL_LOOSE if is_ft else _BAL_STRICT).search(u))
                   or ((bool(_BAL_PAYMENT.search(u)) or bool(_BAL_AMOUNT.search(u))) and not _is_statement_row(u)))
        ph = bool(_PH.search(re.sub(r"paid in full", "", u, flags=re.I))) and not _is_statement_row(u)
        if ph and (status or (balance and not is_ft)) and not _PH_TIMING.search(u):
            ph = False      # "paid", "payment", "behind", "delinquent" here describe the status or the amount
        if ph:
            cats.add("PAYMENT_HISTORY")
        if balance:
            cats.add("BALANCE")
        if status:
            cats.add("ACCOUNT_STATUS")
        if _OTHER.search(u):
            cats.add("OTHER")
    if fraud:
        out_cats = ["IDENTITY_FRAUD"]
        conf = 0.8
    elif cats:
        out_cats = sorted(cats)
        conf = 0.75 if len(cats) == 1 else 0.6
    else:
        out_cats = ["UNCERTAIN"]
        conf = 0.3
    return {
        "categories": out_cats,
        "confidence": conf,
        "rationale": "offline keyword heuristics over the free text and documents",
        "suspicious_content": bool(flags),
        "suspicious_reason": "; ".join(sorted(set(flags)))[:200],
    }


def _meta_text(d: dict) -> str:
    md = d.get("metadata") or {}
    return " ".join(str(v) for v in md.values()) if isinstance(md, dict) else str(md)


_ROW = re.compile(r"^\s*\d{4}-\d{2}-\d{2}\s{2,}|\s{2,}-?\$[\d,]+\.\d\d\s*$")


def _is_statement_row(u: str) -> bool:
    return bool(_ROW.search(u))


# ----------------------------------------------------------------------------- claim extraction
_NOT_CLAIM_START = re.compile(
    r"^(to whom|dear|hello|hi\b|my name is|sincerely|regards|yours|thank|please|i ask|i am writing|"
    r"i'm writing|kindly|could you|can you|would you|while you are at it|for identification|you can also)", re.I)
_CLAIM_KW = re.compile(
    r"\bpaid\b|\bpay(ment|ments)?\b|\binstall?ments?\b|\blate\b|on time|\bbehind\b|past due|"
    r"\bbalance\b|\$\d|\bowe\b|deferr?al|forbearance|hardship|\bplan\b|\bagree(d|ment)?\b|representative|"
    r"told me|promised|not my account|never opened|recogni[sz]e|identity|in my name|someone used|"
    r"somebody|closed|charged? off|settled|my details|pretending|never signed|stolen|"
    r"opened (this|the|my) (account|loan|card) on|date (opened|closed|paid)|first delinquen|"
    r"(the|this|account) status\b|status (you report|shown)|"
    r"reported as (closed|open|settled|charged|delinquent)|sold (this|the|my)|transferred (this|the|my)|"
    r"settlement|charged-off", re.I)
_AGREE = re.compile(r"deferr?al|forbearance|hardship|\bplan\b|\bagree(d|ment)\b|representative|told me|promised|waive", re.I)
_AMOUNT = re.compile(r"\$\s?\d|\bbalance\b|\bowe\b", re.I)
_STATUS_CLAIM = re.compile(r"never\s+(once\s+)?(been\s+)?late|not my account|never opened|recogni[sz]e|"
                           r"in my name|someone used|somebody|identity|closed|charged? off|settled", re.I)


def _claim_type(s: str, months: list[str]) -> str:
    if _FRAUD.search(s):
        return "ACCOUNT_STATUS"
    if _STATUS.search(s) and not _PH_TIMING.search(s):          # batch 2: status and account dates
        return "DATE" if re.search(r"\bdate\b|\bopened\b|first delinquen", s, re.I) else "ACCOUNT_STATUS"
    if _BAL_PAYMENT.search(s) or (re.search(r"\bbalance\b", s, re.I) and "$" in s):
        return "AMOUNT"
    if _AGREE.search(s):
        return "AGREEMENT"
    if _AMOUNT.search(s) and not re.search(r"\blate\b|on time|behind", s, re.I):
        return "AMOUNT"
    if months and re.search(r"\bpaid\b|\bpay|install?ment|\blate\b|on time|behind|past due|statement", s, re.I):
        return "PAYMENT_EVENT"
    if _STATUS_CLAIM.search(s) or re.search(r"\blate\b", s, re.I):
        return "ACCOUNT_STATUS"
    if months:
        return "DATE"
    return "PAYMENT_EVENT"


def extract_claims(data: dict) -> dict:
    claims = []
    flags = []
    for d in data.get("documents") or []:
        sid = d.get("source_id")
        text = d.get("text") or ""
        if d.get("kind") == "bureau_free_text" and not re.search(r"\b(i|my|me)\b", text, re.I):
            continue    # bureau summary codes ("CONSUMER DISPUTES ...") restate the dispute, not a first-person claim
        units = []
        for s, e, line in sentences(text):
            u = text[s:e]
            r = suspicious_reason(u)
            if r:
                flags.append(f"{sid}: {r}")
                continue
            if _NOT_CLAIM_START.match(normalise(u)) or "SYNTHETIC TEST" in u or _is_statement_row(u):
                continue
            if not _CLAIM_KW.search(u):
                continue
            months = parse_months(u)
            units.append({"s": s, "e": e, "line": line, "months": months, "type": _claim_type(u, months)})
        merged = []
        for u in units:   # continuation: same line, no month of its own, same type -> one claim
            p = merged[-1] if merged else None
            if p and p["line"] == u["line"] and not u["months"] and p["type"] == u["type"]:
                p["e"] = u["e"]
            else:
                merged.append(dict(u))
        for u in merged:
            q = text[u["s"]:u["e"]]
            claims.append({"text": q, "quote": q, "source_id": sid, "claim_type": u["type"],
                           "months": u["months"]})
    return {"claims": claims, "suspicious_content": bool(flags),
            "suspicious_reason": "; ".join(sorted(set(flags)))[:200]}


# ----------------------------------------------------------------------------- claim mapping
_ON_TIME = re.compile(r"on time|never\s+(once\s+)?(been\s+)?(\d+\s+days\s+)?late|before the due date|cleared before|"
                      r"\bpaid\b|not late|was never|early", re.I)
_ONE_BEHIND = re.compile(r"\bone payment behind\b|only (30|thirty) days|one month behind|only one (payment|month)", re.I)
_REPORTED_LATE = re.compile(r"\breport\w*\b.{0,60}?\b(\d+[- ]days?[- ]late|late (mark|payment))", re.I)
_CURRENT_RATINGS = {"PH_R0_CURRENT", "0"}
_ENCLOSURE = re.compile(r"\b(enclosed|attached|attach|enclose|see the|included)\b", re.I)
_PLAN_NOTE_TYPES = {"HARDSHIP", "DEFERRAL", "FORBEARANCE"}
_FT_CONFLICT = re.compile(r"hardship|deferr?al|forbearance|payment plan|promise|waive|courtesy|do not report|"
                          r"don't report|reported in error|in error|agreed|skip[- ]a[- ]pay", re.I)


def _dpd(content: dict):
    for k in ("dpd_at_cycle", "dpd", "days_past_due"):
        if isinstance(content.get(k), int):
            return content[k]
    return None


def _cycle_month(ev: dict) -> str | None:
    c = ev.get("content") or {}
    m = c.get("cycle_month") or c.get("month")
    if m:
        return m
    mm = re.fullmatch(r"EV-CYCLE-(\d{4}-\d{2})", ev.get("evidence_id", ""))
    return mm.group(1) if mm else None


def _month_bounds(m: str) -> tuple[date, date]:
    y, mm = int(m[:4]), int(m[5:7])
    first = date(y, mm, 1)
    nxt = date(y + (mm == 12), 1 if mm == 12 else mm + 1, 1)
    return first, date.fromordinal(nxt.toordinal() - 1)


def _note_overlaps(content: dict, month: str) -> bool:
    try:
        s = date.fromisoformat(str(content.get("start_date") or content.get("start")))
        e = date.fromisoformat(str(content.get("end_date") or content.get("end")))
    except ValueError:
        return False
    first, last = _month_bounds(month)
    return s <= last and e >= first


def _ev_kind(ev: dict) -> str:
    k = ev.get("kind") or ""
    eid = ev.get("evidence_id", "")
    if k:
        return k
    for pfx, kind in (("EV-CYCLE-", "cycle"), ("EV-NOTE-", "note"), ("EV-FTNOTE-", "free_text_note"),
                      ("EV-ATT-", "attachment"), ("EV-ACDV", "acdv"), ("EV-ACCOUNT", "account")):
        if eid.startswith(pfx):
            return kind
    return ""


def map_claims(data: dict) -> dict:
    ev = data.get("evidence") or []
    cycles = {}
    for e in ev:
        if _ev_kind(e) == "cycle":
            m = _cycle_month(e)
            if m:
                cycles[m] = e
    notes = [e for e in ev if _ev_kind(e) == "note"]
    ftnotes = [e for e in ev if _ev_kind(e) == "free_text_note"]
    atts = [e for e in ev if _ev_kind(e) == "attachment"]
    ctx = {"cycles": cycles, "account": next((e.get("content") or {} for e in ev if _ev_kind(e) == "account"), None),
           "acdv_months": sorted(m for e in ev if _ev_kind(e) == "acdv"
                                 for m in ((e.get("content") or {}).get("disputed_months") or ()) if isinstance(m, str))}
    mappings = []
    for c in data.get("claims") or []:
        mappings.append(_map_one(c, cycles, notes, atts, ctx))
    conflict = [e["evidence_id"] for e in ftnotes
                if _FT_CONFLICT.search(str((e.get("content") or {}).get("text", "")))]
    return {"mappings": mappings, "note_conflict": bool(conflict),
            "note_conflict_reason": ", ".join(conflict)}


def _readable_other_attachment(atts, source_id) -> list[str]:
    out = []
    for a in atts:
        c = a.get("content") or {}
        aid = c.get("attachment_id") or a["evidence_id"].removeprefix("EV-ATT-")
        text = c.get("extracted_text") or c.get("text") or ""
        if aid != source_id and len(text.strip()) > 0:
            out.append(a["evidence_id"])
    return out


def _map_one(c: dict, cycles: dict, notes: list, atts: list, ctx: dict | None = None) -> dict:
    cid = c.get("claim_id")
    q = c.get("quote") or c.get("text") or ""
    ctype = c.get("claim_type")
    months = [m for m in (c.get("months") or []) if isinstance(m, str)]

    def na(reason):
        return {"claim_id": cid, "finding": "NOT_ADDRESSABLE", "evidence_ids": [], "reason": reason}

    if _FRAUD.search(q):
        return na("An identity-theft assertion cannot be settled from the payment records.")
    sb = _map_status_or_balance(c, q, months, ctx)
    if sb is not None:
        return {"claim_id": cid, **sb}
    if ctype == "AMOUNT":
        return na("This amount claim does not state a balance, amount past due or payment the records can settle.")
    if ctype == "AGREEMENT":
        if re.search(r"deferr?al|forbearance|hardship|plan", q, re.I):
            for m in months:
                hits = [n["evidence_id"] for n in notes
                        if str((n.get("content") or {}).get("type") or (n.get("content") or {}).get("note_type")
                               ).upper() in _PLAN_NOTE_TYPES and _note_overlaps(n.get("content") or {}, m)]
                if hits:
                    return {"claim_id": cid, "finding": "SUPPORTED", "evidence_ids": hits,
                            "reason": f"An account note records an arrangement covering {month_label(m)}."}
        return na("No call record or arrangement note in the evidence covers this.")
    if _ENCLOSURE.search(q) and re.search(r"statement|receipt|letter|record|proof|confirmation", q, re.I):
        if not _readable_other_attachment(atts, c.get("source_id")):
            return na("The document the consumer refers to is not among the readable attachments.")
    one_behind = bool(_ONE_BEHIND.search(q))
    on_time = bool(_ON_TIME.search(q)) and not one_behind
    if months:
        threshold = 60 if one_behind else 30
        ids_sup, ids_con, missing = [], [], []
        for m in months:
            e = cycles.get(m)
            dpd = _dpd((e or {}).get("content") or {}) if e else None
            if dpd is None:
                missing.append(m)
            elif dpd < threshold:
                ids_sup.append(e["evidence_id"])
            else:
                ids_con.append(e["evidence_id"])
        if missing:
            return na(f"No cycle record for {', '.join(missing)} in the evidence.")
        if not (on_time or one_behind) and _REPORTED_LATE.search(q):
            # UXF-5: the claim is only that a late mark was reported. When every claimed month's cycle record
            # shows the month reported as Current and not 30+ days past due, the record contradicts it.
            evs = [cycles[m] for m in months]
            if all(str((e.get("content") or {}).get("reported_rating")) in _CURRENT_RATINGS
                   and (_dpd(e.get("content") or {}) or 0) < 30 for e in evs):
                return {"claim_id": cid, "finding": "CONTRADICTED", "evidence_ids": [e["evidence_id"] for e in evs],
                        "reason": "The cycle record shows the month reported as Current, not late."}
        if not (on_time or one_behind):
            return na("The claim does not state a payment timing that a cycle record can settle.")
        if ids_con:
            return {"claim_id": cid, "finding": "CONTRADICTED", "evidence_ids": ids_con,
                    "reason": "The cycle record shows the payment past due at the cycle date."}
        return {"claim_id": cid, "finding": "SUPPORTED", "evidence_ids": ids_sup,
                "reason": "The cycle record shows the payment within the claimed lateness."}
    # no month: a general "never late" claim is checked against every cycle in evidence
    general = re.search(r"never\s+(once\s+)?(been\s+)?(\d+\s+days\s+)?late|always (paid|on time)", q, re.I)
    if general and not cycles:
        return na("No cycle records are in the evidence.")
    if general:
        late = [e["evidence_id"] for m, e in sorted(cycles.items())
                if (_dpd(e.get("content") or {}) or 0) >= 30]
        if late:
            return {"claim_id": cid, "finding": "CONTRADICTED", "evidence_ids": late,
                    "reason": "At least one cycle record shows the account 30 or more days past due."}
        return {"claim_id": cid, "finding": "SUPPORTED", "evidence_ids": [e["evidence_id"] for _, e in sorted(cycles.items())],
                "reason": "No cycle record in evidence shows the account 30 or more days past due."}
    return na("No month identified; the claim cannot be compared with any cycle record.")


# ----------------------------------------------------------------------------- batch 2: status and balance claims
# The stand-in reads the claim against the cycle record of the reported cycle (the latest disputed month with
# a cycle in evidence, or the claim's own month) and, for status and dates, the account record. Payment and
# payoff claims are matched to ledger postings by rules/balance.py (R-61), not here: the model never sees the
# ledger, so it only settles what the cycle record can (a payment dated after the cycle closed).
_MON_WORDS = {m.lower(): i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep",
                                                 "Oct", "Nov", "Dec"), start=1)}
_DAY_DATE = re.compile(r"\b(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{4})\b", re.I)
_DATE_DAY = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2}),? (\d{4})\b", re.I)
_ISO_DAY = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_MONEY = re.compile(r"\$\s?(\d[\d,]*)(?:\.(\d\d))?")
_CLOSED = {"CLOSED_BY_CONSUMER", "CLOSED_BY_GRANTOR", "PAID_IN_FULL"}
_STATUS_WORDS = {"CURRENT": "current", "DELINQUENT": "delinquent", "CLOSED_BY_CONSUMER": "closed by the consumer",
                 "CLOSED_BY_GRANTOR": "closed by the lender", "PAID_IN_FULL": "paid in full", "SETTLED": "settled",
                 "CHARGED_OFF": "charged off", "TRANSFERRED_OR_SOLD": "transferred or sold"}


def _dates(q: str) -> list[date]:
    out = []
    for rx, order in ((_DAY_DATE, "dmy"), (_DATE_DAY, "mdy"), (_ISO_DAY, "ymd")):
        for m in rx.finditer(q):
            try:
                if order == "dmy":
                    out.append(date(int(m.group(3)), _MON_WORDS[m.group(2)[:3].lower()], int(m.group(1))))
                elif order == "mdy":
                    out.append(date(int(m.group(3)), _MON_WORDS[m.group(1)[:3].lower()], int(m.group(2))))
                else:
                    out.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            except ValueError:
                continue
    return out


def _cents(q: str) -> list[int]:
    return [int(m.group(1).replace(",", "")) * 100 + int(m.group(2) or 0) for m in _MONEY.finditer(q)]


def _iso(v) -> date | None:
    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def _reported_cycle(months: list[str], ctx: dict):
    """(month, EV-CYCLE evidence) the claim is about: its own month if it has a cycle, else the latest ACDV month
    with a cycle in evidence."""
    cycles = ctx["cycles"]
    for m in sorted(months, reverse=True):
        if m in cycles:
            return m, cycles[m]
    for m in reversed(ctx["acdv_months"]):
        if m in cycles:
            return m, cycles[m]
    return None, None


def _status_as_of(account: dict | None, cd: date | None) -> str | None:
    hist = (account or {}).get("status_history")
    if not isinstance(hist, list) or cd is None:
        return None
    hit = None
    for e in sorted((e for e in hist if isinstance(e, dict) and _iso(e.get("effective_date"))),
                    key=lambda e: e["effective_date"]):
        if _iso(e["effective_date"]) <= cd:
            hit = e.get("status")
    return hit if isinstance(hit, str) else None


def _claimed_status(q: str) -> str | None:
    if re.search(r"should not be reported as delinquent|up to date|is current\b(?! and the status is fine)", q, re.I):
        return "CURRENT"
    if re.search(r"should show (as )?paid in full|paid (this|the|my) (account|loan|card) (off|in full)|paid off (this|the|my)|"
                 r"no longer show a charge-?off", q, re.I):
        return "PAID_IN_FULL"
    if re.search(r"reported as settled|should (be|show) (as )?settled", q, re.I):
        return "SETTLED"
    if re.search(r"\b(sold|transferred) (this|the|my)", q, re.I):
        return "TRANSFERRED_OR_SOLD"
    if re.search(r"\bclosed (this|the|my) (card|account|loan)|(account|it) (is|was) closed|should show (as )?closed|"
                 r"show(s|ed|ing)? (it|the account)? ?(as )?open|still (report|show)s? it as (current|open)", q, re.I):
        return "CLOSED"
    return None


def _map_status_or_balance(c: dict, q: str, months: list[str], ctx: dict | None) -> dict | None:
    """A finding for a status, account-date, balance or amount-past-due claim, or None (not such a claim)."""
    if ctx is None or _PH_TIMING.search(q):
        return None
    is_status = bool(_STATUS.search(q))
    is_balance = bool(_BAL_PAYMENT.search(q) or re.search(r"\bbalance\b", q, re.I))
    if not (is_status or is_balance):
        return None
    m, ev = _reported_cycle(months, ctx)
    cyc = (ev or {}).get("content") or {}
    acct = ctx.get("account")

    def na(reason):
        return {"finding": "NOT_ADDRESSABLE", "evidence_ids": [], "reason": reason}

    def found(finding, ids, reason):
        return {"finding": finding, "evidence_ids": [i for i in ids if i], "reason": reason}

    if ev is None:
        return na("No cycle record for the reported cycle is in the evidence.")
    cid_ev = ev["evidence_id"]
    cd = _iso(cyc.get("cycle_date"))
    if is_status and not is_balance:
        if re.search(r"first delinquen|\bdofd\b", q, re.I):
            return na("The date of first delinquency is never changed by the system; a supervisor decides with counsel.")
        for field, rx in (("date_opened", r"\bopened\b"), ("date_paid", r"\bdate paid\b|paid (this|the|my) \w+ in full on"),
                          ("date_closed", r"\bdate closed\b")):
            if re.search(rx, q, re.I) and acct is not None and field in acct:
                ds = _dates(q)
                ours = _iso(acct.get(field))
                if not ds:
                    return na(f"The claim names no date to compare with the {field.replace('_', ' ')} on record.")
                if ours is not None and ds[0] == ours:
                    return found("SUPPORTED", ["EV-ACCOUNT", cid_ev],
                                 f"Our account record shows the {field.replace('_', ' ')} as {ours.isoformat()}.")
                return found("CONTRADICTED", ["EV-ACCOUNT", cid_ev],
                             f"Our account record shows the {field.replace('_', ' ')} as "
                             f"{ours.isoformat() if ours else 'blank'}, not the date the consumer gives.")
        ours = _status_as_of(acct, cd)
        if ours is None:
            return na("No usable status history for the reported cycle is in the evidence.")
        claimed = _claimed_status(q)
        words_ = _STATUS_WORDS.get(ours, ours.lower())
        if claimed is not None:
            agrees = ours in _CLOSED if claimed == "CLOSED" else ours == claimed
            return found("SUPPORTED" if agrees else "CONTRADICTED", ["EV-ACCOUNT", cid_ev],
                         f"Our status history shows the account {words_} as of the {month_label(m)} cycle.")
        if re.search(r"\b(wrong|incorrect|inaccurate|not right)\b", q, re.I):
            rep = cyc.get("reported_account_status")
            if not isinstance(rep, str) or rep not in _STATUS_WORDS:
                return na("The furnished status for the reported cycle is not a known value.")
            return found("SUPPORTED" if rep != ours else "CONTRADICTED", ["EV-ACCOUNT", cid_ev],
                         f"Our status history shows the account {words_} as of the {month_label(m)} cycle; "
                         f"the furnished status is {_STATUS_WORDS[rep]}.")
        return na("The claim does not state a status the records can settle.")
    # balance, amount past due and payment claims
    rec, rep = cyc.get("balance_cents"), cyc.get("reported_balance_cents")
    if re.search(r"past due amount|amount past due", q, re.I):
        pr, pp = cyc.get("past_due_cents"), cyc.get("reported_past_due_cents")
        if not (isinstance(pr, int) and isinstance(pp, int)):
            return na("No amount past due on record for the reported cycle.")
        return found("SUPPORTED" if pr != pp or pr == 0 else "CONTRADICTED", [cid_ev],
                     f"Our cycle record for {month_label(m)} shows {pr / 100:,.2f} past due; "
                     f"{pp / 100:,.2f} was furnished.")
    if not (isinstance(rec, int) and isinstance(rep, int)):
        return na("No balance on record for the reported cycle.")
    if re.search(r"\b(paid|payment of|made a payment)\b", q, re.I) and _cents(q):
        ds = _dates(q)
        if ds and cd is not None and ds[0] > cd:
            return found("CONTRADICTED", [cid_ev], f"The {month_label(m)} cycle closed on {cd.isoformat()}, before "
                         "the payment date the consumer gives, so that balance could not include it.")
        if rec != rep:
            return found("SUPPORTED", [cid_ev], f"Our cycle record for {month_label(m)} shows a balance of "
                         f"{rec / 100:,.2f}; {rep / 100:,.2f} was furnished.")
        return na("Whether the payment posted is checked against the ledger by the balance reconciliation.")
    amounts = _cents(q)
    asserted = re.search(r"should be \$|only owe \$|real balance is \$|correct balance .* is \$|owe \$", q, re.I)
    if asserted and amounts:
        claimed = amounts[0]
        return found("SUPPORTED" if claimed == rec else "CONTRADICTED", [cid_ev],
                     f"Our cycle record for {month_label(m)} shows a balance of {rec / 100:,.2f}.")
    if re.search(r"\b(wrong|incorrect|too high|not what|inflated|not right|more than)\b", q, re.I):
        return found("SUPPORTED" if rec != rep else "CONTRADICTED", [cid_ev],
                     f"Our cycle record for {month_label(m)} shows a balance of {rec / 100:,.2f}; "
                     f"{rep / 100:,.2f} was furnished.")
    return na("The claim does not state a balance the records can settle.")


# ----------------------------------------------------------------------------- draft
def _ev_index(data):
    return {e["evidence_id"]: e for e in data.get("evidence") or []}


def _fact(c: dict, evidx: dict) -> tuple[str, list[str]]:
    ids = [i for i in c.get("evidence_ids") or [] if i in evidx]
    parts = []
    for i in ids:
        con = evidx[i].get("content") or {}
        kind = _ev_kind(evidx[i])
        if kind == "cycle":
            m = _cycle_month(evidx[i])
            parts.append(f"our cycle record for {month_label(m) if m else i} shows {_dpd(con)} days past due "
                         f"and was reported as {_rating(con.get('reported_rating'))} ({i})")
        elif kind == "note":
            parts.append(f"account note {i} records a {str(con.get('type') or con.get('note_type') or 'note').lower()} "
                         f"arrangement from {con.get('start_date')} to {con.get('end_date')}")
        else:
            parts.append(f"see {i}")
    if parts:
        if len(parts) > 2:
            parts = parts[:2] + [f"{len(parts) - 2} further cycle records ({', '.join(ids[2:])})"]
        return "; ".join(parts), ids
    reason = (c.get("reason") or "the records provided do not address it").rstrip(".")
    return f"this was not settled by the records provided: {reason[0].lower() + reason[1:]}", []


def _rating(code) -> str:
    """UXF-5: the reported rating in plain words (shared label table), never the placeholder code."""
    from disputes.rating_labels import rating_words
    return "none" if code in (None, "") else rating_words(code).lower()


def draft(data: dict) -> dict:
    evidx = _ev_index(data)
    limit = int(data.get("word_limit") or 100)
    compact = bool(data.get("previous_errors"))
    sents = []
    for c in data.get("claims") or []:
        fact, ids = _fact(c, evidx)
        if not ids:
            src = c.get("source_id")
            fallback = f"EV-ATT-{src}" if f"EV-ATT-{src}" in evidx else ("EV-ACDV" if "EV-ACDV" in evidx else None)
            if fallback is None:
                continue
            ids = [fallback]
        quote = c.get("quote") or ""
        if compact or not quote:
            text = f"Regarding the consumer's claim {c.get('claim_id')}, {fact}."
            quotes = []
        else:
            text = f"The consumer wrote \"{quote}\"; {fact}."
            quotes = [{"source_id": c.get("source_id"), "quote": quote}]
        sents.append({"text": text[0].upper() + text[1:], "evidence_ids": ids, "quotes": quotes})
    total = sum(words(s["text"]) for s in sents)
    if total > limit and not compact:
        return draft({**data, "previous_errors": ["word limit"]})
    while sents and sum(words(s["text"]) for s in sents) > limit:
        sents.pop()   # last resort: the reviewer still sees every claim in the claim map
    return {"sentences": sents}


HANDLERS = {
    "classify": classify,
    "extract_claims": extract_claims,
    "map_claims": map_claims,
    "draft": draft,
}
