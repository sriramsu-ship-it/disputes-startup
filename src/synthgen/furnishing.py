"""R-55 furnishing record per CRA (mock SoR). ALL OUTPUT IS SYNTHETIC.

For each SoR account: which CRAs the furnisher reports it to (`furnished_to`) and, per CRA and
per cycle, the values last furnished (rating, balance, account status, compliance condition
code). Written to `sor_furnishing.jsonl` beside `sor_accounts.jsonl` and read through
`SystemOfRecord.get_furnishing(account_number)`.

- CRA labels are the generator's synthetic ones (vocab.CRAS: SYNTH-CRA-1..3), not real bureau
  names; the spec's {EQUIFAX, EXPERIAN, TRANSUNION} map onto them one to one.
- Mix (config): share of accounts furnished to 3, 2 or 1 CRA; default 70/20/10 (PRD R-55).
- Every CRA that sent an ACDV for the account is always in `furnished_to` (AC-55.2), so the
  mix is a floor on breadth, never a reason to drop the sending CRA.
- Values: a furnisher sends the same account data to every CRA it furnishes, so the file stores
  the last CYCLES_KEPT cycles once (`cycles`) and `SystemOfRecord.get_furnishing` expands them
  per CRA (`by_cra`). Status and compliance condition code are placeholders (verified=false, U6),
  not Metro 2 codes.
- Deterministic: one random.Random per account, keyed by (key, account_number). No clock.
"""
from __future__ import annotations

import random

from . import vocab

SCHEMA_VERSION = "placeholder-furnishing-0.1"
DEFAULT_MIX = ((3, 0.70), (2, 0.20), (1, 0.10))
STATUS_PLACEHOLDER = "OPEN_PLACEHOLDER"
CCC_PLACEHOLDER = "NONE_PLACEHOLDER"
CYCLES_KEPT = 12


def _breadth(rng: random.Random, mix) -> int:
    r, acc = rng.random(), 0.0
    for k, share in mix:
        acc += share
        if r < acc:
            return k
    return mix[-1][0]


def build(accounts: list[dict], acdvs: list[dict], key: str, mix=DEFAULT_MIX) -> list[dict]:
    """One furnishing record per account, in account order."""
    sending: dict[str, set[str]] = {}
    for e in acdvs:
        a = e.get("acdv") or {}
        no, cra = a.get("account_number"), a.get("cra")
        if isinstance(no, str) and cra in vocab.CRAS:
            sending.setdefault(no, set()).add(cra)
    out = []
    for acct in accounts:
        no = acct["account_number"]
        rng = random.Random(f"{key}:furnishing:{no}")
        must = sorted(sending.get(no, ()))
        k = max(_breadth(rng, mix), len(must), 1)
        others = [c for c in vocab.CRAS if c not in must]
        rng.shuffle(others)
        furnished = sorted(must + others[:k - len(must)])
        cycles = [{"cycle_month": c["cycle_month"], "cycle_date": c["cycle_date"],
                   "reported_rating": c["reported_rating"], "balance": c["balance"],
                   "account_status": STATUS_PLACEHOLDER, "compliance_condition_code": CCC_PLACEHOLDER}
                  for c in acct.get("cycles") or () if isinstance(c, dict)][-CYCLES_KEPT:]
        rec = {"synthetic": True, "schema_version": SCHEMA_VERSION, "schema_status": "placeholder",
               "account_number": no, "furnished_to": furnished, "cycles": cycles}
        add_furnished_status(rec, acct)
        out.append(rec)
    return out


def add_furnished_status(rec: dict, acct: dict) -> dict:
    """R-60 hook: the furnished status, dates and compliance-condition placeholder per cycle, from the
    account's reported cycle values (synthgen.status). A no-op for accounts without status data, so
    existing fixtures are unchanged."""
    from .status import add_furnished_status as _add
    return _add(rec, acct)


def per_cra(rec: dict) -> dict:
    """The stored record as the contract returns it: `by_cra` = {cra: [cycle values furnished]}."""
    out = {k: v for k, v in rec.items() if k != "cycles"}
    out["by_cra"] = {cra: [dict(c) for c in rec.get("cycles") or ()] for cra in rec.get("furnished_to") or ()}
    return out
