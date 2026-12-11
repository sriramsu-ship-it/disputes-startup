"""R-63 synthetic DIRECT (Reg V 1022.43) dispute letters with oracle labels. ALL OUTPUT IS SYNTHETIC.

A direct letter is the consumer writing to the furnisher (mail scan, portal upload or email), so it carries no
ACDV fields: no control number, bureau, dispute codes or due date. Its envelope is our own placeholder shape
(`placeholder-direct-0.1.0`, `disputes_core.contracts.direct_to_dispute`); no public mailroom schema exists.

Each variant is built from a v0 generator case (`synthgen.generator.build_case`) so the mock SoR account and the
letter agree, then re-shaped into a direct envelope. Labels are generator intent, kept in a separate list:

| variant | what it is | oracle |
|---|---|---|
| standard | payment-history letter, complete | case, channel DIRECT, sufficiency SUFFICIENT |
| insufficient | says a month is wrong, gives no reason | sufficiency INSUFFICIENT, missing BASIS (R-64) |
| duplicate_of_acdv | an ACDV on the same account and category 12 days earlier, then this letter | CROSS_CHANNEL link |
| credit_repair | letter states it was prepared by a credit repair organization | sufficiency EXCEPTION (R-64) |
| identity_theft | identity-theft letter | route ESCALATE_FRAUD, never frivolous |
| follow_up_open | a second letter quoting the first one's reference while it is open | correspondence, no new case |
| malformed_date | received date not ISO 8601 | INTAKE_INVALID escalation |

Determinism: every draw comes from random.Random seeded with a string from (seed, variant, index).
Regenerate the demo fixture: ``python -m synthgen.direct``.
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

from synthgen import FIXTURE_SCHEMA_VERSION, GENERATOR_VERSION

DIRECT_SCHEMA_VERSION = "placeholder-direct-0.1.0"
DIRECT_GENERATOR_VERSION = "direct-0.1.0"
SEED = 20261211
VARIANTS = ("standard", "insufficient", "duplicate_of_acdv", "credit_repair", "identity_theft", "follow_up_open",
            "malformed_date")
ROUTES = ("MAIL_SCAN", "UPLOAD", "EMAIL")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def letter_reference(seed: int, key: str) -> str:
    return "SYNDL" + _sha(f"{seed}:{key}")[:10].upper()


def _draft(seed: int, scenario: str, key: str):
    from synthgen.generator import build_case
    return build_case(seed, 0, scenario, case_id=f"DIRECT-{key}", rng_key=f"{seed}:direct:{key}")


def _render_acdv(d) -> dict:
    from synthgen.generator import _finalise_transactions, _render
    if d.account.get("balance_schema") is None:
        _finalise_transactions(d.account, d.rng)
    acdv, _claims = _render(d)
    for a in acdv.get("attachments") or []:
        a["sha256"] = _sha(a["extracted_text"])
    return acdv


def _to_direct(d, acdv: dict, *, seed: int, key: str, route: str, received: date, in_reply_to: str | None = None,
               portal_text: str | None = None) -> dict:
    c = d.acdv["consumer"]
    direct = {
        "synthetic": True,
        "letter_reference": letter_reference(seed, key),
        "intake_route": route,
        "date_received": received.isoformat(),
        "account_number": acdv["account_number"],
        "consumer": {"synthetic": True, "first_name": c["first_name"], "last_name": c["last_name"],
                     "address": dict(c["address"]), "phone": f"000-555-01{int(_sha(key)[:4], 16) % 100:02d}"},
        "portal_text": portal_text,
        "attachments": copy.deepcopy(acdv.get("attachments") or []),
        "in_reply_to": in_reply_to,
    }
    return {"synthetic": True, "fixture_schema_version": DIRECT_SCHEMA_VERSION,
            "generator_version": DIRECT_GENERATOR_VERSION, "seed": seed, "case_id": f"DIRECT-{key}",
            "fixture_meta": {"variant": key.split("-")[0], "days_earlier": 0}, "direct": direct}


def _letter(d, lines: list[str]) -> None:
    from synthgen.generator import _closing, _salutation
    d.letter_sentences = _salutation(d) + [(t, None) for t in lines] + _closing(d)


def _acdv_env(d, acdv: dict, seed: int, key: str) -> dict:
    return {"synthetic": True, "fixture_schema_version": FIXTURE_SCHEMA_VERSION, "generator_version": GENERATOR_VERSION,
            "seed": seed, "case_id": f"ACDV-{key}", "fixture_meta": {"variant": "acdv_twin", "days_earlier": 0},
            "acdv": acdv}


def build_variant(variant: str, *, seed: int = SEED, index: int = 0, received: date = date(2026, 12, 2)) -> dict:
    """{envelopes: [...in intake order], accounts: [...], label: {...}} for one variant."""
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    key = f"{variant}-{index}"
    route = ROUTES[index % len(ROUTES)]
    scenario = "fraud_disguised" if variant == "identity_theft" else "ph_verify"
    d = _draft(seed, scenario, key)
    label = {"synthetic": True, "case_id": f"DIRECT-{key}", "label_source": "generator_intent",
             "generator_version": DIRECT_GENERATOR_VERSION, "variant": variant, "channel": "DIRECT",
             "intake_route": route, "date_received": received.isoformat(), "creates_case": True,
             "sufficiency": "SUFFICIENT", "missing_elements": [], "exception": None,
             "expected_link": None, "expected_route": None, "intake_invalid": False}
    if variant == "insufficient":
        m = d.acdv["disputed_months"][0] if d.acdv.get("disputed_months") else "2026-09"
        from synthgen.generator import month_words
        _letter(d, [f"The {month_words(m)} entry on this account is wrong. Please look at it."])
        label.update(sufficiency="INSUFFICIENT", missing_elements=["BASIS"])
    elif variant == "credit_repair":
        _letter(d, ["My payments on this account were always on time and the late mark is wrong.",
                    "This letter was prepared for me by Example Credit Fixers LLC (SYNTHETIC), a credit repair "
                    "organization, on my behalf."])
        label.update(sufficiency="EXCEPTION", exception="CREDIT_REPAIR_ORGANIZATION")
    elif variant == "identity_theft":
        label.update(expected_route="ESCALATE_FRAUD", sufficiency=None)
    acdv = _render_acdv(d)
    envs, accts = [], [d.account]
    if variant == "duplicate_of_acdv":
        twin = copy.deepcopy(acdv)
        twin["control_number"] = "SYNCNDUP" + _sha(f"{seed}:{key}")[:6].upper()
        twin["date_received"] = (received - timedelta(days=12)).isoformat()
        from disputes.intake.clock import add_business_days
        twin["response_due_date"] = add_business_days(received - timedelta(days=12), 20).isoformat()
        aenv = _acdv_env(d, twin, seed, key)
        aenv["fixture_meta"]["days_earlier"] = 12
        envs.append(aenv)
        label.update(expected_link={"kind": "CROSS_CHANNEL", "with": f"ACDV-{key}", "days_apart": 12})
    env = _to_direct(d, acdv, seed=seed, key=key, route=route, received=received)
    if variant == "malformed_date":
        env["direct"]["date_received"] = received.strftime("%m/%d/%Y")
        label.update(intake_invalid=True, sufficiency=None)
    envs.append(env)
    if variant == "follow_up_open":
        f = _to_direct(d, acdv, seed=seed, key=key + "-reply", route="UPLOAD", received=received + timedelta(days=7),
                       in_reply_to=env["direct"]["letter_reference"],
                       portal_text="Attached is my bank statement showing the payment cleared on time. (SYNTHETIC)")
        f["case_id"] = f"DIRECT-{key}-reply"
        f["fixture_meta"]["days_earlier"] = -7
        stmt = "SYNTHETIC BANK STATEMENT. Payment to Example Bank cleared on the due date."
        f["direct"]["attachments"] = [{"attachment_id": "A1", "file_name": "statement.pdf", "media_type": "application/pdf",
                                       "page_count": 1, "extracted_text": stmt, "sha256": _sha(stmt), "metadata": {}}]
        envs.append(f)
        label.update(follow_up={"case_id": f["case_id"], "expected": "CORRESPONDENCE_ATTACHED"})
    return {"envelopes": envs, "accounts": accts, "label": label}


def generate(seed: int = SEED, per_variant: int = 1) -> dict:
    """Every variant `per_variant` times: {envelopes, accounts, labels}."""
    envs, accts, labels = [], [], []
    for v in VARIANTS:
        for i in range(per_variant):
            b = build_variant(v, seed=seed, index=i)
            envs += b["envelopes"]
            accts += b["accounts"]
            labels.append(b["label"])
    return {"envelopes": envs, "accounts": accts, "labels": labels}


# ---------------------------------------------------------------- committed demo fixture (D1, D2 pair)
DEMO_PACK = (
    ("D1", "standard", "Direct dispute by mail",
     "A consumer wrote to the client directly (Reg V 1022.43). No bureau request: the case shows Our reference, the "
     "intake route and the consumer's contact block, and its due date comes from the placeholder deadline table."),
    ("D2", "duplicate_of_acdv", "Same dispute through two channels",
     "A bureau request (ACDV) and a direct letter on the same account and category, 12 days apart. The cases are "
     "linked as cross-channel duplicates; open Compare to see them side by side."),
)


def build_demo_fixture() -> tuple[list[dict], list[dict], list[dict]]:
    """(envelopes, SoR accounts, furnishing records). Every account has an R-55 furnishing record and the D2 ACDV's
    bureau is among the CRAs furnished (AC-55.2); without it the investigation reads "no furnishing record" for an
    account a bureau has just sent an ACDV on (UX review PR #56 must-fix 4)."""
    from disputes.demo.direct import ACCOUNT_PREFIX
    from synthgen import furnishing
    envs, accts = [], []
    for n, (gid, variant, title, desc) in enumerate(DEMO_PACK, start=1):
        b = build_variant(variant, seed=SEED, index=n - 1)   # D1 index 0 = MAIL_SCAN
        acct_no = f"{ACCOUNT_PREFIX}{n:05d}{b['accounts'][0]['account_number'][-4:]}"
        for e in b["envelopes"]:
            body = e.get("direct") or e.get("acdv")
            body["account_number"] = acct_no
            is_twin = "acdv" in e
            e["fixture_meta"].update({"demo_id": gid + ("-ACDV" if is_twin else ""), "title": title,
                                      "description": desc})
            envs.append(e)
        a = copy.deepcopy(b["accounts"][0])
        a["account_number"] = acct_no
        accts.append(a)
    return envs, accts, furnishing.build(accts, envs, key=f"direct-demo-{SEED}")


def write_demo_fixture(out_dir: Path | None = None) -> Path:
    from disputes.demo.direct import FIXTURE_DIR
    out_dir = out_dir or FIXTURE_DIR
    envs, accts, furn = build_demo_fixture()
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in (("envelopes.jsonl", envs), ("sor_accounts.jsonl", accts), ("sor_furnishing.jsonl", furn)):
        with (out_dir / name).open("w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True) + "\n")
    return out_dir


if __name__ == "__main__":
    print(f"wrote {write_demo_fixture()}")
