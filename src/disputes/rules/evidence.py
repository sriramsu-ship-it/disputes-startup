"""R-08 evidence retrieval from the SystemOfRecord. OWNER: rules agent.

Deterministic. Each item gets an evidence ID, source, retrieval timestamp and SHA-256 of
canonical content. Evidence IDs are stable and human-readable so citations are checkable:
  EV-ACCOUNT, EV-CYCLE-YYYY-MM, EV-PROFILE (reported payment profile), EV-NOTE-<n>,
  EV-FTNOTE-<n> (free-text notes), EV-ATT-<attachment_id>, EV-ACDV, EV-FURNISHING (R-55: CRAs
  furnished and the values last furnished to each for the window).

Conventions (rules module, v1):
- <n> in EV-NOTE-<n> / EV-FTNOTE-<n> is the 1-based position of the note in the SoR record's
  `notes` / `free_text_notes` list; the SoR's own `note_id` is kept in the content.
- The ledger (transactions) has no ID of its own in the scheme: each EV-CYCLE-<month> carries
  the cycle record plus `ledger_transactions`, the transactions posted in that calendar month.
- Window = union over disputed months of [month-2, month+2] (not the min..max span), limited to
  cycles that exist in the SoR. Malformed month strings are kept as disputed months (so the
  comparison produces NO_DATA -> EVIDENCE_MISSING) but do not widen the window.
- EV-ACCOUNT omits the consumer's SSN and DOB (minimisation, ADR-009); nothing in R-09/R-10
  or the drafts needs them.
"""
from __future__ import annotations

import re
from datetime import datetime

from disputes.audit.chain import canonical, sha256_hex
from disputes.contracts_bridge import Dispute
from disputes.domain import Evidence
from disputes_core.contracts import SystemOfRecord  # not re-exported by contracts_bridge yet (see notes)

MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
WINDOW_MONTHS = 2
SOR_SOURCE = "mock_sor"
ACDV_SOURCE = "acdv"
_ACCOUNT_EXCLUDE = {"cycles", "notes", "free_text_notes", "transactions"}
_CONSUMER_EXCLUDE = {"ssn", "dob", "address"}   # address: R-62 compares it, never stores it as evidence

__all__ = ["disputed_months", "gather_evidence", "window_months", "shift_month", "valid_month",
           "make_evidence", "letter_months", "widening_claim_months", "SystemOfRecord"]


def valid_month(m) -> bool:
    return isinstance(m, str) and bool(MONTH_RE.match(m))


def shift_month(m: str, k: int) -> str:
    y, mo = int(m[:4]), int(m[5:7])
    idx = y * 12 + (mo - 1) + k
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def window_months(months: list[str], k: int = WINDOW_MONTHS) -> set[str]:
    out: set[str] = set()
    for m in months:
        if valid_month(m):
            out.update(shift_month(m, d) for d in range(-k, k + 1))
    return out


def disputed_months(dispute: Dispute, claim_months: set[str]) -> list[str]:
    """Months named in the ACDV ∪ months found in claims (R-11), sorted. Empty -> caller
    escalates MONTHS_UNDETERMINED. Blank/non-string entries are dropped; malformed but
    non-blank strings are kept (fail safe: they compare as NO_DATA)."""
    out = set()
    for m in tuple(dispute.disputed_months or ()) + tuple(claim_months or ()):
        if isinstance(m, str) and m.strip():
            out.add(m.strip())
    return sorted(out)


# G-b1 (PM ruling 2026-12-08): a payment-history month named only in the letter widens the comparison window.
# A sentence counts when it names a month AND carries a payment-timing cue; sentences about account dates
# (opened, closed, first delinquency, charge-off, settlement) or the balance are left to R-60 / R-61, which
# compare the cycles of the ACDV and claim months. A letter's date line has no cue and is never swept.
_PH_CUE = re.compile(r"\blate\b|past due|on time|\bpaid\b|\bpayments?\b|\bbehind\b|\bdelinquen|days late|"
                     r"due date|\bmissed\b", re.I)
_NOT_PH = re.compile(r"\bopened\b|\bclosed\b|first delinquen|\bdofd\b|charged? off|\bsettle|\bbalance\b|"
                     r"\bowe\b|transferred|\bsold\b|paid (it )?(off|in full)", re.I)


# PM ruling 2026-12-08 (5): a date inside an account-status or account-date claim ("I opened this account in March
# 2019", "settled on 2 Sep 2025") names when an account event happened, not a disputed reporting month. Such a claim
# does not widen the disputed months (R-08); R-60 compares the furnished dates in DATES_CHECK instead. Claims of any
# other type (payment events, amounts, agreements) still widen, and G-b1 letter months are unchanged.
_STATUS_DATE_TYPES = frozenset({"ACCOUNT_STATUS", "DATE"})
_STATUS_DATE_CUE = re.compile(r"\bopen(ed|ing)?\b|\bclos(ed|ing)\b|first delinquen|\bdofd\b|charged?[\s-]off|\bsettle|"
                              r"transferred|\bsold\b|paid (it |this |the |my )?(account |loan |card )?(off|in full)|"
                              r"date (opened|closed|paid)|\bstatus\b|bankrupt", re.I)


def widening_claim_months(claims) -> set[str]:
    """Months from claims that widen the disputed months (R-08). Pure; claim text is regex-matched as data only."""
    out: set[str] = set()
    for c in claims or ():
        ms = tuple(getattr(c, "months", None) or ())
        if not ms:
            continue
        text = f"{getattr(c, 'quote', '') or ''} {getattr(c, 'text', '') or ''}"
        if getattr(c, "claim_type", None) in _STATUS_DATE_TYPES and _STATUS_DATE_CUE.search(text):
            continue
        out.update(ms)
    return out


def letter_months(dispute: Dispute) -> list[str]:
    """Months (YYYY-MM, sorted) named in a payment-timing sentence of any attachment's text (the consumer's
    letter and documents). Pure and deterministic; reads text as data only. The caller adds these to the
    payment-history comparison months (G-b1); a month with no SoR cycle then compares NO_DATA ->
    EVIDENCE_MISSING (R-10), which only ever adds an escalation."""
    from disputes.agents.text import parse_months, sentences
    out: set[str] = set()
    for a in dispute.attachments or ():
        text = a.extracted_text or ""
        for s, e, _ in sentences(text):
            u = text[s:e]
            if _PH_CUE.search(u) and not _NOT_PH.search(u):
                out.update(m for m in parse_months(u) if valid_month(m))
    return sorted(out)


# ------------------------------------------------------------------ G-b2 referenced-enclosure check
# (docs/engineering/proposed-guards-b2-b4.md). The letter says it encloses or attaches a document ("Enclosed is my
# bank statement", "I am including my bank statement", "Copies of my receipts are attached"); if the ACDV carries no
# attachment beyond the letter itself, decide() blocks VERIFIED with CLAIM_UNRESOLVED (rule G-b2). Text is data:
# regex-matched only. Deliberately narrow: a document noun must sit next to the enclosure verb, so "I am attaching
# what I have, but please check your own records" and "I have attached nothing" do not match, and the letter itself
# ("Attached is my dispute letter", "a copy of this letter") is not a referenced document.
GB2_RULE_ID = "G-b2"
GB2_TEXT = "consumer refers to a document we did not receive"
# PM ruling 2026-12-08 (product policy, not a legal requirement): any consumer-authored letter that yields zero
# claims blocks VERIFIED with CLAIM_UNRESOLVED under its own rule ID.
GB2_NO_CLAIMS_RULE_ID = "G-b2.NO_CLAIMS"
GB2_NO_CLAIMS_TEXT = "we could not identify what the consumer contests, so a person reads it"
# A consumer-authored letter, for G-b2 (PM ruling 2026-12-08): readable text written in the first person singular
# ("I", "my", "me"), or text that itself says a document is enclosed (a cover note is a letter). decide() also
# treats any attachment a claim was taken from as a letter. Bank statements, receipts and scans are not letters:
# they carry no first-person text, or no readable text at all. Errs toward "letter" (the fail-safe side: being a
# letter adds checks and never makes an enclosure "received").
_FIRST_PERSON_I = re.compile(r"\bI\b")                    # capital "I" only: a lower-case "i" is not a pronoun
_FIRST_PERSON = re.compile(r"\b(?:[Mm]y|MY|[Mm]e|[Mm]ine|[Mm]yself)\b")   # not "ME" (Maine in an address)


def is_consumer_letter(text) -> bool:
    """G-b2: True when an attachment's text reads as a consumer-authored letter (first person singular, or it
    refers to an enclosed document). Pure and deterministic. Unreadable or empty text is not a letter (R-03
    escalates it as DOC_UNREADABLE)."""
    if not isinstance(text, str) or not text.strip():
        return False
    return bool(_FIRST_PERSON_I.search(text) or _FIRST_PERSON.search(text)
                or enclosure_references([("x", text)]))


_DOC = (r"(?:(?:bank|credit\s+card|checking|savings|account|billing|monthly|card|loan|mortgage|utility)\s+)?"
        r"(?:statements?|receipts?|proof|cop(?:y|ies)|documents?|documentation|paperwork|records?|screenshots?|"
        r"confirmations?|cancell?ed\s+checks?|check\s+images?|invoices?|evidence|pay\s*stubs?|bills?|"
        r"(?:payoff|settlement|paid[\s-]in[\s-]full|bank|zero[\s-]balance)\s+letters?|letters?\s+from|"
        r"credit\s+reports?|police\s+reports?|identity\s+theft\s+reports?|ftc\s+reports?|affidavits?|"
        r"driver'?s\s+licen[cs]e|(?:photo\s+)?id|social\s+security\s+card)")
_VERB_A = (r"(?:enclos(?:e|ed|es|ing)|attach(?:ed|es|ing)?|includ(?:e|ed|es|ing)|please\s+find|"
           r"(?:i\s+am|i'm|i\s+have|i've|i)\s+(?:sending|sent|send|providing|provided|submitting|submitted))")
_GAP = r"(?:[\w'$/-]+\s+){0,4}?"
# A: verb, then within a few words (no punctuation crossed, except one comma after the verb) the document noun.
_ENCL_A = re.compile(r"\b" + _VERB_A + r"\b,?\s+" + _GAP + r"(?:the\s+|my\s+|a\s+|an\s+)?" + _DOC + r"\b", re.I)
# B: the document noun, then within a few words "enclosed", "attached" or "included".
_ENCL_B = re.compile(r"\b" + _DOC + r"\b,?\s+" + r"(?:[\w'$/-]+\s+){0,5}?(?:[\w'$/-]+,\s*)?" + r"(?:is\s+|are\s+)?(?:enclosed|attached|included)\b", re.I)
_ENCL_NEG = re.compile(r"\b(?:not|never|no|nothing|unable|cannot|can't|couldn't|don't|didn't|won't|will|would|"
                       r"if|once|when|should|may|might|forgot|forget|neglected)\b[^.;:!?]{0,25}$", re.I)
_SELF_LETTER = re.compile(r"\bcop(?:y|ies)\s+of\s+(?:this|my|the|our)\s+(?:dispute\s+)?(?:letter|dispute|request)\b",
                          re.I)
_INCLUDE_ONLY = re.compile(r"^includ", re.I)


def enclosure_references(attachments) -> list[dict]:
    """G-b2: sentences in attachment text that say a document is enclosed or attached. `attachments` is an
    iterable of (attachment_id, text). Returns [{attachment_id, excerpt}] in text order, at most one per sentence.
    Pure and deterministic; the caller decides whether the ACDV carries anything beyond the letter."""
    from disputes.agents.text import sentences
    out: list[dict] = []
    for att_id, text in attachments or ():
        if not isinstance(text, str) or not text:
            continue
        for s, e, _ in sentences(text):
            u = text[s:e]
            for rx in (_ENCL_A, _ENCL_B):
                hit = None
                for m in rx.finditer(u):
                    span = m.group(0)
                    if _SELF_LETTER.search(u[m.start():m.end() + 40]):
                        continue
                    if rx is _ENCL_A and _INCLUDE_ONLY.match(span) and not re.match(r"including\s+my\b", span, re.I):
                        continue   # "include(d)" alone is too common ("my balance included a fee"); only "including my …"
                    if _ENCL_NEG.search(u[max(0, m.start() - 40):m.start()]):
                        continue   # "I did not attach…", "I will attach…", "if you need, I can send copies"
                    hit = m
                    break
                if hit is not None:
                    out.append({"attachment_id": str(att_id), "excerpt": " ".join(hit.group(0).split())[:80]})
                    break
    return out


def make_evidence(evidence_id: str, kind: str, source: str, now: datetime, content: dict) -> Evidence:
    return Evidence(evidence_id=evidence_id, kind=kind, source=source, retrieved_at=now,
                    sha256=sha256_hex(canonical(content)), content=content)


def _acdv_content(d: Dispute) -> dict:
    return {
        "channel": d.channel, "source_schema_version": d.source_schema_version,
        "raw_payload_sha256": d.raw_payload_sha256, "synthetic": d.synthetic,
        "control_number": d.control_number, "cra": d.cra,
        "date_received": d.date_received, "response_due_date": d.response_due_date,
        "account_number": d.account_number, "consumer_name": d.consumer_name,
        "dispute_codes": list(d.dispute_codes), "disputed_months": list(d.disputed_months),
        "free_text": d.free_text,
        "attachment_ids": [a.attachment_id for a in d.attachments],
    }


def _account_content(acct: dict) -> dict:
    c = {k: v for k, v in acct.items() if k not in _ACCOUNT_EXCLUDE}
    if isinstance(c.get("consumer"), dict):
        c["consumer"] = {k: v for k, v in c["consumer"].items() if k not in _CONSUMER_EXCLUDE}
    return c


def gather_evidence(dispute: Dispute, sor: SystemOfRecord, months: list[str], now: datetime) -> list[Evidence]:
    """Account record, cycles for disputed months ±2 months, reported profile, structured notes,
    free-text notes, attachments and the ACDV itself. Missing account -> return what exists
    (the comparison will produce NO_DATA -> EVIDENCE_MISSING)."""
    ev: list[Evidence] = [make_evidence("EV-ACDV", "acdv", ACDV_SOURCE, now, _acdv_content(dispute))]
    for a in dispute.attachments:
        ev.append(make_evidence(f"EV-ATT-{a.attachment_id}", "attachment", ACDV_SOURCE, now, {
            "attachment_id": a.attachment_id, "file_name": a.file_name, "media_type": a.media_type,
            "page_count": a.page_count, "sha256": a.sha256, "extracted_text": a.extracted_text,
            "metadata": dict(a.metadata or {}),
        }))

    acct = sor.get_account(dispute.account_number) if dispute.account_number else None
    if not isinstance(acct, dict):
        return ev

    ev.append(make_evidence("EV-ACCOUNT", "account", SOR_SOURCE, now, _account_content(acct)))

    cycles = [c for c in acct.get("cycles") or () if isinstance(c, dict)]
    ev.append(make_evidence("EV-PROFILE", "profile", SOR_SOURCE, now, {
        "account_number": acct.get("account_number"),
        "profile": [{"cycle_month": c.get("cycle_month"), "reported_rating": c.get("reported_rating")}
                    for c in cycles],
    }))

    window = window_months(months)
    txns = [t for t in acct.get("transactions") or () if isinstance(t, dict)]
    by_month: dict[str, list[dict]] = {}
    for c in cycles:
        if c.get("cycle_month") in window:
            by_month.setdefault(c["cycle_month"], []).append(c)
    for m in sorted(by_month):
        rows = by_month[m]
        if len(rows) == 1:
            content = dict(rows[0])
        else:
            # Several SoR cycle rows for one month: never pick one silently. No DPD/rating at the
            # top level -> R-09 NO_DATA; R-10 also raises EVIDENCE_CONFLICT on `conflicting_rows`.
            content = {"cycle_month": m, "conflicting_rows": [dict(r) for r in rows]}
        content["ledger_transactions"] = [t for t in txns if str(t.get("posted_date", ""))[:7] == m]
        ev.append(make_evidence(f"EV-CYCLE-{m}", "cycle", SOR_SOURCE, now, content))

    for i, n in enumerate(acct.get("notes") or (), start=1):
        ev.append(make_evidence(f"EV-NOTE-{i}", "note", SOR_SOURCE, now, dict(n) if isinstance(n, dict) else {"raw": n}))
    for i, n in enumerate(acct.get("free_text_notes") or (), start=1):
        ev.append(make_evidence(f"EV-FTNOTE-{i}", "free_text_note", SOR_SOURCE, now,
                                dict(n) if isinstance(n, dict) else {"text": n}))
    furn = _furnishing_content(dispute, sor, window)
    if furn is not None:
        ev.append(make_evidence("EV-FURNISHING", "furnishing", SOR_SOURCE, now, furn))
    return ev


def _furnishing_content(dispute: Dispute, sor, window: set[str]) -> dict | None:
    """R-55: which CRAs the account is furnished to and, per CRA, the values last furnished for the
    disputed window (or the latest cycle when no month is known). None when the SoR has no record
    (or does not implement get_furnishing)."""
    get = getattr(sor, "get_furnishing", None)
    rec = get(dispute.account_number) if callable(get) else None
    if not isinstance(rec, dict):
        return None
    by_cra = {}
    for cra in rec.get("furnished_to") or ():
        rows = [dict(c) for c in (rec.get("by_cra") or {}).get(cra) or () if isinstance(c, dict)]
        inside = [c for c in rows if c.get("cycle_month") in window]
        by_cra[cra] = inside or rows[-1:]
    return {"account_number": rec.get("account_number"), "schema_version": rec.get("schema_version"),
            "furnished_to": list(rec.get("furnished_to") or ()), "sending_cra": dispute.cra,
            "sending_cra_furnished": dispute.cra in (rec.get("furnished_to") or ()), "by_cra": by_cra}
