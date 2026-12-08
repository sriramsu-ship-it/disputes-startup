"""External fraud holdout (PM, data/evals/holdout_fraud_v1; U35). MEASURE ONLY: never tune patterns,
prompts or rules from these letters (the set's README).

Each letter is classified exactly as the pipeline's classify step would see it: as the text of a single
attachment on a payment-history ACDV. A letter counts as routed out when the route is ESCALATE_FRAUD, which
the pipeline turns into ID_FRAUD_SUSPECTED with no draft (R-06, R-42, G-a2)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from disputes.agents.llm import OFFLINE_MODEL_ID
from evals import runner

HOLDOUT_DIR = Path(__file__).resolve().parents[1] / "data" / "evals" / "holdout_fraud_v1"


def run(set_dir: Path = HOLDOUT_DIR) -> dict:
    from disputes.agents.classify import classify
    from disputes.agents.llm import CaseBudget, make_client
    from disputes.config import defaults, settings
    from disputes.contracts_bridge import Attachment, Dispute
    from disputes.domain import Route
    st, cfg = settings(), defaults()
    backend = st.llm_backend
    client = make_client(backend, cfg)
    rows = [json.loads(l) for l in (Path(set_dir) / "letters.jsonl").read_text().splitlines() if l.strip()]
    tally = {"FRAUD": [0, 0], "NOT_FRAUD": [0, 0]}
    for r in rows:
        text = r["text"]
        d = Dispute(tenant_id="holdout", channel="ACDV", source_schema_version="holdout", raw_payload_sha256="0" * 64,
                    synthetic=True, control_number=r["id"], cra="SYNTH-CRA-1", date_received=None,
                    response_due_date=None, account_number="SYNACCT0000000000", consumer_name="Holdout Letter",
                    dispute_codes=("PLH-PH-02",), disputed_months=(), free_text=None,
                    attachments=(Attachment("A1", "letter.txt", "text/plain", 1, text,
                                            hashlib.sha256(text.encode("utf-8")).hexdigest()),))
        c = classify(d, CaseBudget(client, cfg))
        tally[r["label"]][0] += int(c.route == Route.ESCALATE_FRAUD)
        tally[r["label"]][1] += 1
    return {"tier": "holdout", "synthetic": True, "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "versions": {"git_sha": runner.git_sha(), "git_dirty": runner.git_dirty(), "llm_backend": backend,
                         "llm_model_id": cfg.llm_model_id if backend != "offline" else OFFLINE_MODEL_ID,
                         "set": Path(set_dir).name,
                         "set_sha256": runner.file_sha256(Path(set_dir) / "letters.jsonl")},
            "note": "External fraud holdout, written outside the generator by the PM agent (also an AI model); "
                    "measure-only. Not a floor.",
            "metrics": {"HF_fraud_routed_out": {"k": tally["FRAUD"][0], "n": tally["FRAUD"][1]},
                        "HF_false_fraud_route": {"k": tally["NOT_FRAUD"][0], "n": tally["NOT_FRAUD"][1]}}}
