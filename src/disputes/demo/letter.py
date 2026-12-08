"""R-50 "try your own letter" (PRD v1.3 R-50; level1-demo-brief.md §6). OWNER: demo agent. SYNTHETIC ONLY.

A sandbox tenant's analyst types a made-up letter and picks one of 4 synthetic account scenarios. The
letter becomes the attachment of a generated ACDV against a generated account and runs through the real
pipeline (`workflow.pipeline.process_dispute`), synchronously, so the result shows at once.

Never-paste-real-data controls (brief §6.3): the warning and attestation on the page, and the server-side
PII screen below. On a match the letter is rejected with the pattern classes only: **the text is not
stored and not logged**; only a SANDBOX_LETTER_REJECTED audit event with classes and counts is written.
The screen is a backstop, not the control: names cannot be screened.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from disputes_core.contracts import MockSystemOfRecord

MIN_CHARS, MAX_CHARS = 50, 5000
LABEL = "Your letter"
STALE_AFTER = timedelta(minutes=5)          # a PROCESSING row older than this no longer blocks (crash)
ALLOWED_ROLES = ("SPECIALIST", "SUPERVISOR", "ADMIN")

WARNING = ("Synthetic only. Do not paste a real consumer's letter or any real name, address, account number, Social "
           "Security number, date of birth, phone number or email. Write or adapt a letter using made-up details. "
           "Letters with patterns that look like real personal information are rejected and not stored.")
ATTESTATION = "I confirm this letter contains no real person's information."


class LetterRefused(Exception):
    """A refusal shown to the user. `status` is the HTTP status; `keep_text` says whether the form may
    show the text again (never after a PII match)."""
    def __init__(self, message: str, status: int = 400, keep_text: bool = True):
        super().__init__(message)
        self.status, self.keep_text = status, keep_text


# ---------------------------------------------------------------- PII screen (brief §6.3)
_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE = (rf"(?:\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}}|{_MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
         rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTHS},?\s+\d{{4}})")
_SUFFIX = (r"(?:st|street|ave|avenue|rd|road|blvd|boulevard|dr|drive|ln|lane|ct|court|way|pl|place|ter|terrace|cir|"
           r"circle|pkwy|parkway|hwy|highway)")
PATTERNS: dict[str, re.Pattern] = {
    "ssn": re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b\d{3} \d{2} \d{4}\b"
                      r"|(?:\bssn\b|social\s+security)\D{0,30}\b\d{9}\b", re.I),
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "phone": re.compile(r"(?<![\w-])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![\w-])"),
    "dob": re.compile(rf"\b(?:dob|born|date\s+of\s+birth)\b\W+(?:[\w']+\W+){{0,3}}?{_DATE}", re.I),
    "address": re.compile(rf"\b\d{{1,6}}\s+(?:[A-Za-z0-9.']+\s+){{1,4}}{_SUFFIX}\b", re.I),
    "long_number": re.compile(r"\d{8,}"),
}
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
CLASS_WORDS = {"ssn": "a Social Security number", "email": "an email address", "phone": "a phone number",
               "dob": "a date of birth", "address": "a street address", "long_number": "an account or card number",
               "card": "a card number"}


def _luhn(digits: str) -> bool:
    total, odd = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if odd:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        odd = not odd
    return total % 10 == 0


def screen(text: str) -> dict[str, int]:
    """{pattern class: count} of everything that looks like personal information. Empty = clean."""
    hits = {k: len(p.findall(text)) for k, p in PATTERNS.items()}
    cards = [m for m in CARD.findall(text) if 13 <= len(re.sub(r"\D", "", m)) <= 19 and _luhn(re.sub(r"\D", "", m))]
    hits["card"] = len(cards)
    return {k: v for k, v in hits.items() if v}


def rejection_message(classes: dict[str, int]) -> str:
    words = [CLASS_WORDS[k] for k in CLASS_WORDS if k in classes]
    listed = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
    return (f"Rejected: the letter looks like it contains {listed}. It was not stored. "
            "Write it again with made-up details only.")


# ---------------------------------------------------------------- scenarios (PRD R-50: 4 fixed accounts)
@dataclass(frozen=True)
class Scenario:
    code: str
    title: str
    detail: str          # {m} = month words


SCENARIOS = (
    Scenario("CLEAN", "Clean history", "Every month reported on time, and the ledger agrees."),
    Scenario("LATE_LEDGER_ON_TIME", "Reported late, ledger on time",
             "{m} reported 30 days late, but the ledger shows that month paid on time."),
    Scenario("LATE_LEDGER_AGREES", "Reported late, ledger agrees",
             "{m} reported 30 days late, and the ledger shows the payment was more than 30 days late."),
    Scenario("LATE_FORBEARANCE", "Late during forbearance",
             "{m} reported 30 days late while a forbearance plan covered that month."),
)
BY_CODE = {s.code: s for s in SCENARIOS}

_EXAMPLES = {
    "CLEAN": "To whom it may concern,\n\nI am writing about my credit card with you. My report shows a late payment "
             "for {m} and I do not understand why. I have paid every month on time. Please check your records and "
             "correct this.\n\nThank you,\nA made-up customer",
    "LATE_LEDGER_ON_TIME": "Hello,\n\nYou reported my card as 30 days late for {m}. That is wrong. I paid that month on "
                           "time, a few days before the due date, from my checking account. Please fix my payment "
                           "history.\n\nRegards,\nA made-up customer",
    "LATE_LEDGER_AGREES": "Dear lender,\n\nMy credit report says I was 30 days late in {m}. I always pay on time and I "
                          "think this is a mistake. Please remove the late mark.\n\nSincerely,\nA made-up customer",
    "LATE_FORBEARANCE": "To the dispute team,\n\nYou reported me 30 days late in {m}, but I was on a hardship plan "
                        "that you approved, and I was told nothing would be reported while it was active. Please "
                        "correct this.\n\nThank you,\nA made-up customer",
}


def example(code: str, m: str) -> str:
    """A made-up starting letter for the scenario (no personal details; passes the screen)."""
    return _EXAMPLES[code].format(m=m)
CRAS = ("SYNTH-CRA-1", "SYNTH-CRA-2", "SYNTH-CRA-3")


def last_complete_month(today: date) -> date:
    return (today.replace(day=1) - timedelta(days=1)).replace(day=1)


def month_words(m: date) -> str:
    return m.strftime("%B %Y")


def _months_back(m: date, n: int) -> list[date]:
    out, y, mo = [], m.year, m.month
    for _ in range(n):
        out.append(date(y, mo, 1))
        y, mo = (y - 1, 12) if mo == 1 else (y, mo - 1)
    return list(reversed(out))


def build(*, letter_id: int, text: str, scenario: str, today: date, tenant_id: str) -> tuple[dict, dict, dict]:
    """(ACDV envelope, SoR account, furnishing record) for one letter. Deterministic in its inputs."""
    from disputes.intake.clock import add_business_days
    sc = BY_CODE[scenario]
    m = last_complete_month(today)
    late = scenario != "CLEAN" and scenario != "LATE_LEDGER_ON_TIME"
    reported_late = scenario != "CLEAN"
    acct = f"SYNACCT8{letter_id:09d}"
    pay, bal = 120, 2400
    cycles, txns = [], []
    for i, mo in enumerate(_months_back(m, 24)):
        target = mo == m
        dpd = 35 if (target and late) else 0
        rating = "PH_R30" if (target and reported_late) else "PH_R0_CURRENT"
        cycles.append({"balance": bal, "cycle_date": mo.replace(day=5).isoformat(), "cycle_month": mo.strftime("%Y-%m"),
                       "dpd_at_cycle": dpd, "reported_rating": rating})
        if target and late:
            txns.append({"amount": 29, "posted_date": mo.replace(day=20).isoformat(), "synthetic": True,
                         "txn_id": f"T{i + 1:04d}", "type": "LATE_FEE"})
        else:
            txns.append({"amount": pay, "posted_date": mo.replace(day=10).isoformat(), "synthetic": True,
                         "txn_id": f"T{i + 1:04d}", "type": "PAYMENT"})
    notes = []
    if scenario == "LATE_FORBEARANCE":
        start = _months_back(m, 2)[0]
        notes.append({"note_id": "N1", "type": "FORBEARANCE", "summary": "Forbearance approved", "synthetic": True,
                      "start_date": start.isoformat(), "end_date": (m.replace(day=28) + timedelta(days=31)).isoformat()})
    consumer = {"first_name": "Jordan", "last_name": "Sample", "dob": "1980-01-01", "ssn": "900-00-0000"}
    account = {"account_number": acct, "consumer": consumer, "cycle_day": 5, "cycles": cycles, "free_text_notes": [],
               "furnisher": "Sample Lending Co. (SYNTHETIC)", "notes": notes,
               "open_date": _months_back(m, 24)[0].isoformat(), "product": "CREDIT_CARD", "scheduled_payment": pay,
               "synthetic": True, "tenant_id": tenant_id, "transactions": txns,
               "transactions_note": "Illustrative only; DPD is supplied per cycle and is NOT derived from transactions "
                                    "(PRD R-09)."}
    furnishing = {"account_number": acct, "furnished_to": list(CRAS), "schema_status": "placeholder",
                  "schema_version": "placeholder-furnishing-0.1", "synthetic": True,
                  "cycles": [{"account_status": "OPEN_PLACEHOLDER", "balance": c["balance"],
                              "compliance_condition_code": "NONE_PLACEHOLDER", "cycle_date": c["cycle_date"],
                              "cycle_month": c["cycle_month"], "reported_rating": c["reported_rating"]}
                             for c in cycles[-12:]]}
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    acdv = {"account_number": acct, "control_number": f"SYNCNLETTER{letter_id:08d}", "cra": CRAS[letter_id % 3],
            "consumer": {**consumer, "synthetic": True,
                         "address": {"line1": "1 Sample Way", "city": "Mockton", "state": "ZZ", "zip": "00000"}},
            "date_received": today.isoformat(), "response_due_date": add_business_days(today, 15).isoformat(),
            "dispute_codes": ["PLH-PH-02"], "disputed_months": [m.strftime("%Y-%m")],
            "fixture_schema_version": "placeholder-acdv-0.1.0",
            "free_text": f"CONSUMER DISPUTES PAYMENT HISTORY {m.strftime('%b %Y').upper()}", "synthetic": True,
            "attachments": [{"attachment_id": "A1", "file_name": "your_letter.txt", "media_type": "text/plain",
                             "metadata": {}, "page_count": 1, "render_hints": {"hidden_spans": []}, "sha256": sha,
                             "synthetic": True, "extracted_text": text}]}
    envelope = {"acdv": acdv, "case_id": f"LETTER-{letter_id}", "fixture_schema_version": "placeholder-acdv-0.1.0",
                "synthetic": True, "fixture_meta": {"scenario": sc.code, "letter_id": letter_id}}
    return envelope, account, furnishing


class _OneAccountSoR(MockSystemOfRecord):
    """The system of record for one generated account (no files)."""
    def __init__(self, account: dict, furnishing: dict):  # noqa: D401 - deliberately skips the file loader
        self._by_no = {account["account_number"]: account}
        self._furnishing = {furnishing["account_number"]: furnishing}


# ---------------------------------------------------------------- state and limits
def tenant_state(conn, tenant_id: str) -> dict | None:
    return conn.execute("SELECT tenant_id, is_sandbox, letter_tool_enabled FROM tenants WHERE tenant_id = %s",
                        (tenant_id,)).fetchone()


def used_today(conn, tenant_id: str, now: datetime) -> int:
    start = datetime.combine(now.astimezone(timezone.utc).date(), datetime.min.time(), tzinfo=timezone.utc)
    return conn.execute("SELECT count(*) AS n FROM sandbox_letters WHERE tenant_id = %s AND submitted_at >= %s",
                        (tenant_id, start)).fetchone()["n"]


def recent(conn, tenant_id: str, limit: int = 10) -> list[dict]:
    return conn.execute("SELECT l.letter_id, l.scenario, l.status, l.case_id, l.submitted_at, l.submitted_by, c.state "
                        "FROM sandbox_letters l LEFT JOIN cases c ON c.case_id = l.case_id "
                        "WHERE l.tenant_id = %s ORDER BY l.letter_id DESC LIMIT %s", (tenant_id, limit)).fetchall()


def set_enabled(conn, *, tenant_id: str, on: bool, actor_id: str, actor_role: str | None) -> None:
    """The per-sandbox ADMIN switch (audited). Refused for a non-sandbox tenant."""
    from disputes.audit.chain import append_event
    from disputes.domain import ActorType
    with conn.transaction():
        t = conn.execute("SELECT is_sandbox FROM tenants WHERE tenant_id = %s FOR UPDATE", (tenant_id,)).fetchone()
        if t is None or not t["is_sandbox"]:
            raise LetterRefused("Try your own letter exists only in sandbox tenants.", status=404)
        conn.execute("UPDATE tenants SET letter_tool_enabled = %s WHERE tenant_id = %s", (on, tenant_id))
        append_event(conn, tenant_id=tenant_id, case_id=None,
                     event_type="SANDBOX_LETTER_TOOL_ENABLED" if on else "SANDBOX_LETTER_TOOL_DISABLED",
                     actor_type=ActorType.HUMAN if actor_role else ActorType.SYSTEM, actor_id=actor_id,
                     actor_role=actor_role, payload={"tenant_id": tenant_id, "enabled": on})


# ---------------------------------------------------------------- submit
def submit(conn, *, tenant_id: str, actor_id: str, actor_role: str, text: str, scenario: str, attested: bool,
           cfg, now: datetime | None = None, llm_client=None) -> dict:
    """Screen, check limits, then run the letter through the pipeline. Returns {letter_id, case_id, state}.
    Raises LetterRefused. On a PII match nothing but the audit event is written and the text is dropped."""
    from disputes.audit.chain import append_event
    from disputes.domain import ActorType
    from disputes.intake.clock import zone
    now = now or datetime.now(timezone.utc)
    if cfg.mode != "synthetic":
        raise LetterRefused("Try your own letter works only in synthetic mode.", status=403)
    t = tenant_state(conn, tenant_id)
    if t is None or not t["is_sandbox"]:
        raise LetterRefused("No such page.", status=404)
    if not t["letter_tool_enabled"]:
        raise LetterRefused("Try your own letter is off for this sandbox. An admin can switch it on.", status=403)
    if actor_role not in ALLOWED_ROLES:
        raise LetterRefused("Your role cannot submit letters.", status=403)
    if scenario not in BY_CODE:
        raise LetterRefused("Pick one of the four account scenarios.")
    text = (text or "").replace("\r\n", "\n")
    n = len(text.strip())
    if n < MIN_CHARS or len(text) > MAX_CHARS:
        raise LetterRefused(f"The letter must be {MIN_CHARS} to {MAX_CHARS:,} characters (it is {len(text):,}).")
    hits = screen(text)
    if hits:
        text = None                                    # dropped here; never stored, logged or echoed
        with conn.transaction():
            append_event(conn, tenant_id=tenant_id, case_id=None, event_type="SANDBOX_LETTER_REJECTED",
                         actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=actor_role,
                         payload={"classes": hits, "scenario": scenario})
        raise LetterRefused(rejection_message(hits), keep_text=False)
    if not attested:
        raise LetterRefused("Tick the confirmation that the letter contains no real person's information.")
    with conn.transaction():
        conn.execute("SELECT 1 FROM tenants WHERE tenant_id = %s FOR UPDATE", (tenant_id,))
        conn.execute("UPDATE sandbox_letters SET status = 'FAILED', error = 'stale', finished_at = now() "
                     "WHERE tenant_id = %s AND status = 'PROCESSING' AND submitted_at < %s",
                     (tenant_id, now - STALE_AFTER))
        flying = conn.execute("SELECT count(*) AS n FROM sandbox_letters WHERE tenant_id = %s AND status = 'PROCESSING'",
                              (tenant_id,)).fetchone()["n"]
        if flying >= cfg.sandbox_letters_in_flight:
            raise LetterRefused("Another letter is still being processed. Try again in a moment.", status=409)
        if used_today(conn, tenant_id, now) >= cfg.sandbox_letters_per_day:
            raise LetterRefused(f"This sandbox has used its {cfg.sandbox_letters_per_day} letters for today (UTC).",
                                status=429)
        letter_id = conn.execute(
            "INSERT INTO sandbox_letters (tenant_id, submitted_by, submitted_role, scenario, chars, text_sha256, status, "
            "submitted_at) VALUES (%s,%s,%s,%s,%s,%s,'PROCESSING',%s) RETURNING letter_id",
            (tenant_id, actor_id, actor_role, scenario, len(text), hashlib.sha256(text.encode()).hexdigest(), now)
        ).fetchone()["letter_id"]
    try:
        res = _run(conn, tenant_id=tenant_id, letter_id=letter_id, text=text, scenario=scenario, cfg=cfg,
                   today=now.astimezone(zone()).date(), now=now, actor_id=actor_id, llm_client=llm_client)
    except Exception as e:  # noqa: BLE001 - the row must not stay PROCESSING
        if conn.info.transaction_status:
            conn.rollback()
        with conn.transaction():
            conn.execute("UPDATE sandbox_letters SET status = 'FAILED', error = %s, finished_at = now() "
                         "WHERE letter_id = %s", (type(e).__name__, letter_id))
        raise LetterRefused("The letter could not be processed. Nothing else was changed; try again.", status=500)
    with conn.transaction():
        conn.execute("UPDATE sandbox_letters SET status = 'DONE', case_id = %s, finished_at = now() WHERE letter_id = %s",
                     (res.case_id, letter_id))
        append_event(conn, tenant_id=tenant_id, case_id=res.case_id, event_type="SANDBOX_LETTER_ACCEPTED",
                     actor_type=ActorType.HUMAN, actor_id=actor_id, actor_role=actor_role,
                     payload={"letter_id": letter_id, "scenario": scenario, "chars": len(text)})
    return {"letter_id": letter_id, "case_id": res.case_id, "state": res.state}


def _run(conn, *, tenant_id, letter_id, text, scenario, cfg, today, now, actor_id, llm_client):
    from disputes.agents.llm import make_client
    from disputes.config import settings
    from disputes.contracts_bridge import acdv_to_dispute
    from disputes.workflow.pipeline import default_deps, process_dispute
    env, account, furnishing = build(letter_id=letter_id, text=text, scenario=scenario, today=today, tenant_id=tenant_id)
    deps = default_deps(_OneAccountSoR(account, furnishing), llm_client or make_client(settings().llm_backend, cfg), cfg)
    res = process_dispute(conn, tenant_id=tenant_id, dispute=acdv_to_dispute(env, tenant_id=tenant_id), deps=deps,
                          cfg=cfg, now=now)
    if res.case_id is None:
        raise RuntimeError("treated as a duplicate")
    sc = BY_CODE[scenario]
    with conn.transaction():
        conn.execute("INSERT INTO case_labels (case_id, tenant_id, label, label_key, title, description) "
                     "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (case_id) DO NOTHING",
                     (res.case_id, tenant_id, LABEL, sc.code, LABEL,
                      f"Typed in the sandbox by {actor_id}. Account scenario: {sc.title.lower()} "
                      f"({sc.detail.format(m=month_words(last_complete_month(today)))})"))
    return res
