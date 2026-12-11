"""ADR-004 integration boundary: canonical model and adapter protocols.

Stage 0 scope: shape only. `FixtureAcdvSource` reads synthetic fixture files and
maps the PLACEHOLDER ACDV fields to `Dispute`. It does NOT validate (R-02 is
Stage 1); a malformed fixture maps to a Dispute with None/raw values so intake can
escalate it later. Nothing here may import synthgen.oracle (test-enforced).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Protocol

SUPPORTED_FIXTURE_SCHEMA_VERSIONS = {"placeholder-acdv-0.1.0"}
# R-63: a consumer's direct dispute (Reg V 12 CFR 1022.43) arriving by mail scan, upload or email. Our own
# placeholder shape (no public schema exists for a mailroom feed); synthetic fixtures only.
DIRECT_FIXTURE_SCHEMA_VERSIONS = {"placeholder-direct-0.1.0"}
CHANNEL_ACDV = "ACDV"
CHANNEL_DIRECT = "DIRECT"
INTAKE_ROUTES = ("MAIL_SCAN", "UPLOAD", "EMAIL")


class UnsupportedSchemaVersion(ValueError):
    pass


@dataclass(frozen=True)
class Attachment:
    attachment_id: str
    file_name: str
    media_type: str
    page_count: int
    extracted_text: str
    sha256: str
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Dispute:
    """Channel-agnostic canonical dispute: ACDV (bureau) or DIRECT (consumer to furnisher, Reg V 1022.43)."""
    tenant_id: str
    channel: str                    # "ACDV" | "DIRECT"
    source_schema_version: str
    raw_payload_sha256: str
    synthetic: bool
    control_number: str | None
    cra: str | None
    date_received: str | None       # raw string; parsed and validated in Stage 1 intake
    response_due_date: str | None
    account_number: str | None
    consumer_name: str | None
    dispute_codes: tuple[str, ...]
    disputed_months: tuple[str, ...]
    free_text: str | None
    attachments: tuple[Attachment, ...]
    # R-62 red-flag check: salted digests of the identity fields the bureau sent (SSN last 4, date of birth),
    # so they can be compared with the system of record without storing the values (ADR-009 minimisation).
    identity_digest: tuple[tuple[str, str], ...] = ()
    # R-63 DIRECT only: how the letter reached us ("MAIL_SCAN" | "UPLOAD" | "EMAIL"; None on ACDV) and the
    # consumer's contact block as written in the letter (name, street, city, state, zip, phone). PII: shown
    # masked in the case header (UXF-4 reveal), initials only to a client (PM ruling 2026-12-08 (1)).
    intake_route: str | None = None
    consumer_contact: dict | None = None
    # R-63 DIRECT only: "Our reference" of an earlier letter that this one answers (printed on our letters and
    # quoted by the consumer). PM ruling 2026-12-08 (2): before the earlier case closes, the letter is attached to
    # it as correspondence; after close, it opens a new case linked to the closed one.
    follow_up_to: str | None = None


def identity_digest(account_number: str | None, *, ssn: str | None, dob: str | None) -> tuple[tuple[str, str], ...]:
    """(("dob", sha256), ("ssn_last4", sha256)) for the fields present; salted with the account number."""
    out = []
    digits = "".join(ch for ch in str(ssn or "") if ch.isdigit())
    for name, value in (("dob", (dob or "").strip()), ("ssn_last4", digits[-4:] if len(digits) >= 4 else "")):
        if value and account_number:
            out.append((name, hashlib.sha256(f"{account_number}|{name}|{value}".encode("utf-8")).hexdigest()))
    return tuple(out)


class AcdvSource(Protocol):
    def fetch(self) -> Iterator[Dispute]: ...


class SystemOfRecord(Protocol):
    def get_account(self, account_number: str) -> dict | None: ...
    # R-55: which CRAs the account is furnished to and the values last furnished to each, per
    # cycle. None when the furnisher has no furnishing record for the account.
    def get_furnishing(self, account_number: str) -> dict | None: ...


class ResponseSink(Protocol):
    def write_package(self, package: dict) -> str: ...


class LlmClient(Protocol):
    """Stage 2. Pinned model ID; no tools; structured output only (ADR-005/006)."""
    model_id: str
    def complete_json(self, prompt_template_id: str, data: dict, schema: dict) -> dict: ...


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def acdv_to_dispute(envelope: dict, tenant_id: str = "synthetic-tenant-0") -> Dispute:
    ver = envelope.get("fixture_schema_version")
    if ver not in SUPPORTED_FIXTURE_SCHEMA_VERSIONS:
        raise UnsupportedSchemaVersion(f"fixture_schema_version {ver!r} not supported")
    a = envelope["acdv"]
    c = a.get("consumer") or {}
    first, last = (c.get("first_name") or "").strip(), (c.get("last_name") or "").strip()
    name = f"{first} {last}" if first and last else None   # R-02: a blank part is a missing required field (intake C1)
    return Dispute(
        tenant_id=tenant_id, channel="ACDV", source_schema_version=ver,
        raw_payload_sha256=hashlib.sha256(canonical_json(a).encode("utf-8")).hexdigest(),
        synthetic=bool(envelope.get("synthetic")) and bool(a.get("synthetic")),
        control_number=a.get("control_number"), cra=a.get("cra"),
        date_received=a.get("date_received"), response_due_date=a.get("response_due_date"),
        account_number=a.get("account_number"), consumer_name=name,
        dispute_codes=tuple(a.get("dispute_codes") or ()),
        disputed_months=tuple(a.get("disputed_months") or ()),
        free_text=a.get("free_text"),
        identity_digest=identity_digest(a.get("account_number"), ssn=c.get("ssn"), dob=c.get("dob")),
        attachments=tuple(Attachment(x["attachment_id"], x["file_name"], x["media_type"], x["page_count"],
                                     x["extracted_text"], x["sha256"],
                                     # render hints carried for R-03 hidden-text detection (intake C2)
                                     {**dict(x.get("metadata") or {}),
                                      **({"render_hints": x["render_hints"]} if x.get("render_hints") else {})})
                          for x in a.get("attachments") or ()),
    )


def direct_to_dispute(envelope: dict, tenant_id: str = "synthetic-tenant-0") -> Dispute:
    """R-63 mapper for a direct-dispute envelope. Like `acdv_to_dispute` it does NOT validate: raw values (or
    None) are carried and intake decides. No ACDV field is required (no control number, bureau, dispute codes
    or due date); the letter reference is carried as `control_number` so a re-delivered letter is a duplicate
    (R-04), and shown as "Our reference"."""
    ver = envelope.get("fixture_schema_version")
    if ver not in DIRECT_FIXTURE_SCHEMA_VERSIONS:
        raise UnsupportedSchemaVersion(f"fixture_schema_version {ver!r} not supported for a direct dispute")
    a = envelope["direct"]
    c = a.get("consumer") or {}
    first, last = (c.get("first_name") or "").strip(), (c.get("last_name") or "").strip()
    name = f"{first} {last}" if first and last else (first or last or None)
    addr = c.get("address") or {}
    contact = {"name": name, "street": addr.get("line1"), "city": addr.get("city"), "state": addr.get("state"),
               "zip": addr.get("zip"), "phone": c.get("phone")}
    return Dispute(
        tenant_id=tenant_id, channel=CHANNEL_DIRECT, source_schema_version=ver,
        raw_payload_sha256=hashlib.sha256(canonical_json(a).encode("utf-8")).hexdigest(),
        synthetic=bool(envelope.get("synthetic")) and bool(a.get("synthetic")),
        control_number=a.get("letter_reference"), cra=None,
        date_received=a.get("date_received"), response_due_date=None,
        account_number=a.get("account_number"), consumer_name=name,
        dispute_codes=(), disputed_months=(),
        free_text=a.get("portal_text"),
        attachments=tuple(Attachment(x["attachment_id"], x["file_name"], x["media_type"], x["page_count"],
                                     x["extracted_text"], x["sha256"],
                                     {**dict(x.get("metadata") or {}),
                                      **({"render_hints": x["render_hints"]} if x.get("render_hints") else {})})
                          for x in a.get("attachments") or ()),
        intake_route=a.get("intake_route"),
        consumer_contact={k: v for k, v in contact.items() if v not in (None, "")} or None,
        follow_up_to=_text_or_none(a.get("in_reply_to")),
    )


def _text_or_none(v) -> str | None:
    return v.strip() or None if isinstance(v, str) else None


def envelope_to_dispute(envelope: dict, tenant_id: str = "synthetic-tenant-0") -> Dispute:
    """Pick the mapper by fixture_schema_version (ACDV or DIRECT). Unknown versions are rejected."""
    if isinstance(envelope, dict) and envelope.get("fixture_schema_version") in DIRECT_FIXTURE_SCHEMA_VERSIONS:
        return direct_to_dispute(envelope, tenant_id=tenant_id)
    return acdv_to_dispute(envelope, tenant_id=tenant_id)


class DirectDisputeSource(Protocol):
    """ADR-004: added for R-63 (Reg V direct disputes). A mailroom scan feed, portal upload or email inbox."""
    def fetch(self) -> Iterator[Dispute]: ...


class FixtureDirectSource:
    def __init__(self, path: Path):
        self.path = Path(path)

    def fetch(self) -> Iterator[Dispute]:
        with self.path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield direct_to_dispute(json.loads(line))


class FixtureAcdvSource:
    def __init__(self, path: Path):
        self.path = Path(path)

    def fetch(self) -> Iterator[Dispute]:
        with self.path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield acdv_to_dispute(json.loads(line))


class MockSystemOfRecord:
    """Accounts from sor_accounts.jsonl; furnishing records (R-55) from sor_furnishing.jsonl in
    the same folder, when that file exists."""
    FURNISHING_FILE = "sor_furnishing.jsonl"

    def __init__(self, path: Path):
        self._by_no = _load_by_account(Path(path))
        f = Path(path).with_name(self.FURNISHING_FILE)
        self._furnishing = _load_by_account(f) if f.exists() else {}

    def get_account(self, account_number: str) -> dict | None:
        return self._by_no.get(account_number)

    def get_furnishing(self, account_number: str) -> dict | None:
        rec = self._furnishing.get(account_number)
        if rec is None:
            return None
        # Stored once per account (same values to every CRA); returned per CRA (R-55 contract).
        out = {k: v for k, v in rec.items() if k != "cycles"}
        out["by_cra"] = {cra: [dict(c) for c in rec.get("cycles") or ()] for cra in rec.get("furnished_to") or ()}
        return out


def _load_by_account(path: Path) -> dict:
    out = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                a = json.loads(line)
                out[a["account_number"]] = a
    return out


class StubResponseSink:
    """Records packages in memory. Nothing leaves the process."""
    def __init__(self):
        self.packages: list[dict] = []

    def write_package(self, package: dict) -> str:
        self.packages.append(package)
        return hashlib.sha256(canonical_json(package).encode("utf-8")).hexdigest()
