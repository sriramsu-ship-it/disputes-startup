"""Builder for the batch 2 guided cases G9-G12 (ALL SYNTHETIC). Moved here from `disputes.demo.batch2` so
the platform package never imports `synthgen` (test_platform_foundation); the platform seeds from the
committed files in ``data/fixtures/guided_b2_v1``. Regenerate: ``python -m synthgen.guided_b2``.
See `disputes.demo.batch2` for the pack table."""
from __future__ import annotations

import copy
import hashlib
import json
import random
from pathlib import Path

from disputes.demo.batch2 import FIXTURE_DIR
from disputes.demo.guided import DUE_BUSINESS_DAYS

PACK_VERSION = "guided-b2-1.0.0"
SEED = 20261208
# FIXTURE_DIR comes from disputes.demo.batch2 (src/data/fixtures/guided_b2_v1). A local redefinition here pointed at
# <repo>/data and made `python -m synthgen.guided_b2` write outside src/ (fixed 2026-12-08).
FIRST_ID = "G9"

# gid -> (title, description, builder key)
PACK = (
    ("G9", "Status: first delinquency date differs",
     "The date of first delinquency we furnish differs from our record. The system never changes that date: "
     "it escalates for a supervisor, with counsel, and shows the status timeline."),
    ("G10", "Status: modify",
     "We still furnish the account as current, but our record shows it {status}. The system proposes our "
     "status for that cycle, not a deletion."),
    ("G11", "Balance: payment missing",
     "A payment posted before the cycle date is missing from the balance we furnished. The ledger reconciles to "
     "our record, so the system proposes our balance and cites the posting."),
    ("G12", "Three categories on one dispute",
     "Payment history, account status and balance disputed together. Payment history and status match; only "
     "the balance differs, so one Modify carries the corrected balance."),
)


def _account_for(gid: str, last4: str) -> str:
    return f"SYNACCT9{int(gid[1:]):05d}{last4}"


def _control_for(gid: str) -> str:
    return "SYNCNGUIDED" + gid


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _letter(d, lines: list[str]) -> None:
    from synthgen.generator import _closing, _salutation
    d.letter_sentences = _salutation(d) + [(t, None) for t in lines] + _closing(d)


def _draft(name: str, cats: list[str], key: str):
    from synthgen import tables
    from synthgen.generator import _base
    rng = random.Random(f"{SEED}:guided-b2:{key}")
    d = _base(rng, f"GUIDED-{key}", name, cats)
    d.acdv["dispute_codes"] = [tables.codes_for(c)[0] for c in cats]
    return d, rng


def _month_words(m: str) -> str:
    from synthgen import vocab
    return f"{vocab.MONTH_NAMES[int(m[5:7]) - 1]} {m[:4]}"


def _g9():
    from synthgen import status
    d, rng = _draft("st_dofd_conflict", ["ACCOUNT_STATUS"], "G9")
    # "shift": our record has a DOFD and we furnish a different one (the brief's "differs"). A furnished DOFD with
    # none in our record is "No record" since the PR #51 UX review (item 3), which this case does not illustrate.
    status.sc_st_dofd_conflict(d, kind="shift")
    d.acdv["free_text"] = "CONSUMER DISPUTES ACCOUNT STATUS"
    _letter(d, ["I dispute the account status and the dates you report for this account.",
                "They do not match my own records. Please check the account status and dates and correct them."])
    return d, rng


def _g10():
    from synthgen import status
    d, rng = _draft("st_status_modify", ["ACCOUNT_STATUS"], "G10")
    status.STATUS_SCENARIOS["st_status_modify"][1](d)
    d.acdv["free_text"] = "CONSUMER DISPUTES ACCOUNT STATUS"
    from disputes.rules.status import status_table
    last = sorted(d.account["status_history"], key=lambda e: e["effective_date"])[-1]["status"]
    word = status_table()["statuses"][last]["label"].lower()
    _letter(d, [f"This account is {word} now, but the account status you report still shows it as current.",
                f"It should be reported as {word}."])
    d.status_word = word
    return d, rng


def _g11(key: str = "G11", cats: tuple = ("BALANCE",)):
    from synthgen import balance
    d, rng = _draft("bal_modify_missing_posting", list(cats), key)
    balance.BALANCE_SCENARIOS["bal_modify_missing_posting"][1](d)
    m = d.acdv["disputed_months"][0]
    c = next(x for x in d.account["cycles"] if x["cycle_month"] == m)
    return d, rng, m, c


def _g11_letter(d, c) -> None:
    rep = c["reported_balance_cents"]
    _letter(d, [f"The balance you report, ${rep // 100:,}.{rep % 100:02d}, is too high.",
                "A transfer I made before the statement date is not included in it. Please correct the balance."])


def _g12():
    from synthgen import status
    d, rng, m, c = _g11("G12", ("PAYMENT_HISTORY", "ACCOUNT_STATUS", "BALANCE"))
    status.add_status_fields(d.account)          # baseline: furnished status and dates equal our record
    d.acdv["free_text"] = "CONSUMER DISPUTES PAYMENT HISTORY, ACCOUNT STATUS AND BALANCE"
    rep = c["reported_balance_cents"]
    _letter(d, [f"My payments for {_month_words(m)} were on time.",
                "The account status you report is wrong.",
                f"The balance you report, ${rep // 100:,}.{rep % 100:02d}, is too high."])
    return d, rng


def build_fixture() -> tuple[list[dict], list[dict], list[dict]]:
    """(envelopes, sor_accounts, furnishing) for G9-G12, in PACK order. Dates are placeholders until seeding."""
    from synthgen import FIXTURE_SCHEMA_VERSION, GENERATOR_VERSION, furnishing, status
    from synthgen.generator import _render
    built = {}
    built["G9"] = _g9()
    built["G10"] = _g10()
    d, rng, _m, c = _g11()
    _g11_letter(d, c)
    built["G11"] = (d, rng)
    built["G12"] = _g12()
    envs, accts = [], []
    for gid, title, desc in PACK:
        d, rng = built[gid]
        status.add_identity_fields(d.account, rng, address=d.acdv["consumer"].get("address"))
        acdv, _claims = _render(d)
        new_acct = _account_for(gid, acdv["account_number"][-4:])
        acdv["account_number"] = new_acct
        acdv["control_number"] = _control_for(gid)
        for a in acdv.get("attachments") or []:
            a["sha256"] = _sha(a["extracted_text"])
        acct = copy.deepcopy(d.account)
        acct["account_number"] = new_acct
        desc = desc.format(status=getattr(d, "status_word", ""))
        envs.append({"synthetic": True, "fixture_schema_version": FIXTURE_SCHEMA_VERSION,
                     "generator_version": GENERATOR_VERSION, "seed": SEED, "case_id": f"GUIDED-{gid}",
                     "fixture_meta": {"guided_id": gid, "pack_version": PACK_VERSION, "scenario": d.scenario,
                                      "title": title, "description": desc, "due_business_days": DUE_BUSINESS_DAYS,
                                      "days_earlier": 0},
                     "acdv": acdv})
        accts.append(acct)
    furn = furnishing.build(accts, envs, key=f"{SEED}:guided-b2")
    return envs, accts, furn


def write_fixture(out_dir: Path = FIXTURE_DIR) -> None:
    envs, accounts, furn = build_fixture()
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in (("acdvs.jsonl", envs), ("sor_accounts.jsonl", accounts), ("sor_furnishing.jsonl", furn)):
        with (out_dir / name).open("w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True) + "\n")




if __name__ == "__main__":
    write_fixture()
    print(f"wrote {FIXTURE_DIR}")
