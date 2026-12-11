"""Shared helpers for the agents tests (no tests here).

`build_evidence` mirrors the evidence-ID scheme documented in disputes/rules/evidence.py so the
agents module can be tested before the rules agent's gather_evidence lands. It is a TEST
fixture builder, not product code. Content shapes are the agents module's assumptions; they are
listed in docs/engineering/stage-notes/agents.md for the integrator.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from disputes.contracts_bridge import Dispute, acdv_to_dispute
from disputes.domain import Evidence

FIXTURES = Path(__file__).resolve().parents[1] / "data" / "fixtures" / "seed20261019_n200"
NOW = datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc)


def _ev(eid, kind, content, source="mock_sor") -> Evidence:
    h = hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()
    return Evidence(evidence_id=eid, kind=kind, source=source, retrieved_at=NOW, sha256=h, content=content)


def _shift(month: str, k: int) -> str:
    y, m = int(month[:4]), int(month[5:7])
    t = y * 12 + (m - 1) + k
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def build_evidence(dispute: Dispute, account: dict | None, months) -> list[Evidence]:
    """Evidence via the real rules.evidence.gather_evidence (merged on main) over a one-account SoR."""
    from disputes.rules.evidence import gather_evidence

    class _Sor:
        def get_account(self, n):
            return account if account and account.get("account_number", n) == n else None
    return gather_evidence(dispute, _Sor(), sorted(months), NOW)


def load_fixture_cases(path: Path = FIXTURES):
    """[(dispute, account|None, label)] for the 200 committed fixtures (tests only read labels)."""
    accts = {}
    for line in (path / "sor_accounts.jsonl").read_text().splitlines():
        if line.strip():
            a = json.loads(line)
            accts[a["account_number"]] = a
    acdvs = [json.loads(l) for l in (path / "acdvs.jsonl").read_text().splitlines() if l.strip()]
    labels = [json.loads(l) for l in (path / "labels.jsonl").read_text().splitlines() if l.strip()]
    assert [a["case_id"] for a in acdvs] == [l["case_id"] for l in labels]
    out = []
    for env, lab in zip(acdvs, labels):
        d = acdv_to_dispute(env)
        out.append((d, accts.get(d.account_number), lab))
    return out


def batch_cases(batch):
    accts = {a["account_number"]: a for a in batch["accounts"]}
    out = []
    for env, lab in zip(batch["acdvs"], batch["labels"]):
        d = acdv_to_dispute(env)
        out.append((d, accts.get(d.account_number), lab))
    return out


class FakeClient:
    """Scripted LlmClient: `responses` is a list of dicts / exceptions / callables, consumed per
    attempt; `delay_s` sleeps before answering (for timeout tests)."""

    def __init__(self, responses, model_id="fake-model-1", delay_s=0.0):
        self.responses = list(responses)
        self.model_id = model_id
        self.delay_s = delay_s
        self.calls = []

    def complete_json(self, prompt_template_id, data, schema):
        import time
        from disputes.agents.llm import input_hashes, load_template
        from disputes.domain import LlmCallRecord
        self.calls.append((prompt_template_id, data))
        if self.delay_s:
            time.sleep(self.delay_s)
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if callable(r) and not isinstance(r, dict):
            r = r(prompt_template_id, data)
        if isinstance(r, BaseException):
            raise r
        return r, LlmCallRecord(model_id=self.model_id, prompt_template_id=prompt_template_id,
                                prompt_sha256=load_template(prompt_template_id)[2],
                                input_sha256s=input_hashes(data), output=r, error=None, latency_ms=0,
                                tokens_in=10, tokens_out=5, cost_usd=0.0, attempt=1)


def make_dispute(text="", free_text="CONSUMER DISPUTES PAYMENT HISTORY", codes=("PLH-PH-01",),
                 months=("2026-03",), extra_attachments=(), file_name="letter.txt", metadata=None):
    from disputes.contracts_bridge import Attachment
    atts = []
    if text is not None:
        atts.append(Attachment("A1", file_name, "text/plain", 1, text, "0" * 64, dict(metadata or {})))
    atts.extend(extra_attachments)
    return Dispute(tenant_id="synthetic-tenant-0", channel="ACDV", source_schema_version="placeholder-acdv-0.1.0",
                   raw_payload_sha256="0" * 64, synthetic=True, control_number="SYNCN-TEST", cra="SYNTH-CRA-1",
                   date_received="2026-10-01", response_due_date="2026-10-31", account_number="SYNACCT0000000001",
                   consumer_name="Test Person", dispute_codes=tuple(codes), disputed_months=tuple(months),
                   free_text=free_text, attachments=tuple(atts))


def cycle_ev(month, dpd, rating):
    return _ev(f"EV-CYCLE-{month}", "cycle", {"cycle_month": month, "dpd_at_cycle": dpd, "reported_rating": rating})


def note_ev(n, typ, start, end):
    return _ev(f"EV-NOTE-{n}", "note", {"note_id": f"N{n}", "type": typ, "start_date": start, "end_date": end})


def ftnote_ev(n, text):
    return _ev(f"EV-FTNOTE-{n}", "free_text_note", {"note_id": f"F{n}", "text": text})


def att_ev(aid, text, file_name="letter.txt"):
    return _ev(f"EV-ATT-{aid}", "attachment", {"attachment_id": aid, "file_name": file_name, "extracted_text": text},
               source="acdv")


def write_sor(path: Path, accounts: list[dict], envs: list[dict]) -> Path:
    """Write a mock SoR (sor accounts at `path`) AND its R-55 furnishing file beside it, so every account is
    furnished to the CRA that sent its ACDV, as in the generated fixture sets. Without the furnishing file
    FURNISHING_RECORD reads NOT_FOUND and R-54.NOTHING_FOUND escalates (rules 2.1.0). SYNTHETIC."""
    from synthgen import furnishing
    path.write_text("".join(json.dumps(a) + "\n" for a in accounts))
    recs = furnishing.build(accounts, envs, "test")
    path.with_name("sor_furnishing.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    return path
