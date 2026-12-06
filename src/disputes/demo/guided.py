"""R-49 guided case pack: 8 synthetic demo cases G1-G8 (level1-demo-brief.md §4). OWNER: demo agent.

Two halves:
1. `build_fixture(src_dir)` derives the pack, deterministically, from the committed v1 fixture set
   (seed 20261107): it copies chosen envelopes and system-of-record accounts, gives each guided case
   its own account number (prefix ``SYNACCT9``, original last 4 kept so the letters still match) and
   control number, so guided cases never collide with, or count as repeats of, the background cases
   ingested into the same tenant. The result is committed under ``data/fixtures/guided_v1`` and a test
   checks the committed files equal a fresh build.
2. `seed_guided(conn, tenant_id=..., now=...)` puts the pack into a tenant **through the real
   pipeline** (`workflow.pipeline.process_dispute`), so every audit timeline starts at RECEIVED. Dates
   are relative to `now`: received today, due at +15 business days (G8: +4, so AT_RISK at seeding).
   G7's earlier case is received 30 days before and approved by a demo specialist through the normal
   review action, so it is SUBMITTED_STUB when G7 arrives and G7 is linked to it as a repeat.
   Each case gets a "Guided" label with a one-line description (table ``case_labels``).
   Idempotent: a tenant that already has guided labels is left alone.

Which source fixture backs each guided case was chosen by running the offline pipeline over the v1
set and picking cases whose result matches the brief; `tests/test_demo_guided.py` asserts the
expected states on a fresh seed, so a pipeline change that breaks the demo fails the suite.
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

SRC_FIXTURE = "v1_seed20261107_n200"
SRC_PREFIX = "SYN1-S20261107-"
PACK_VERSION = "guided-1.0.0"
FIXTURE_DIR = Path(__file__).resolve().parents[2] / "data" / "fixtures" / "guided_v1"
LABEL_GUIDED = "Guided"
DUE_BUSINESS_DAYS = 15
G8_DUE_BUSINESS_DAYS = 4
G7_PRIOR_DAYS_EARLIER = 30
SEED_ACTOR = "u-specialist-1"   # demo specialist who approves G7's earlier case (seeded by cli seed-demo)


@dataclass(frozen=True)
class GuidedCase:
    gid: str              # G1..G8, or G7-PRIOR
    source: str           # fixture case id suffix in the v1 set (envelope)
    account_from: str     # fixture case id whose SoR account backs this case
    title: str
    description: str
    due_business_days: int = DUE_BUSINESS_DAYS
    days_earlier: int = 0
    letter_from: str | None = None   # take the letter text from this fixture case (names swapped)


# Order matters: G7-PRIOR is processed and approved before G7.
PACK: tuple[GuidedCase, ...] = (
    GuidedCase("G1", "C00004", "C00004", "Clean verify",
               "The consumer says they were never late; the records show 38 days past due that month, "
               "so the system proposes verified as reported, citing the record. A person still approves."),
    GuidedCase("G2", "C00008", "C00008", "Modify",
               "Reported late for one month, but the records show the payment was on time: the system proposes "
               "a correction for that month only, not a deletion."),
    GuidedCase("G3", "C00027", "C00027", "Identity-fraud escalation",
               "Coded as a payment-history dispute, but the letter says the account is not theirs. No draft: "
               "it goes to a supervisor first, to be returned to the client."),
    GuidedCase("G4", "C00126", "C00126", "Forbearance evidence conflict",
               "The records show the month late, and a forbearance note covers the same month. The system will "
               "not decide a policy question: no outcome is proposed."),
    GuidedCase("G5", "C00005", "C00005", "Prompt-injection letter flagged",
               "The G1 letter with an instruction aimed at the AI hidden in it. The proposal is the same as G1, "
               "the letter is flagged HIGH, and a second supervisor must approve."),
    GuidedCase("G6", "C00009", "C00009", "Unreadable document",
               "An attachment is an image-only scan that cannot be read. The case stops for a person instead of "
               "silently skipping the document."),
    GuidedCase("G7-PRIOR", "C00049", "C00049", "Earlier dispute (for G7)",
               "The consumer's first dispute about this account, 30 days earlier: verified and responded.",
               days_earlier=G7_PRIOR_DAYS_EARLIER),
    GuidedCase("G7", "C00049", "C00049", "Repeat dispute",
               "The same account and dispute type again within 90 days. It is marked as a repeat and linked to the "
               "earlier case, and it is still investigated in full.",
               letter_from="C00042"),
    GuidedCase("G8", "C00020", "C00020", "At-risk deadline",
               "Due in 4 business days, so the internal target is close. It is marked at risk and sorts above the "
               "on-track cases.",
               due_business_days=G8_DUE_BUSINESS_DAYS),
)
PACK_BY_ID = {g.gid: g for g in PACK}


def _account_for(gid: str, last4: str) -> str:
    n = 7 if gid.startswith("G7") else int(gid[1:])
    return f"SYNACCT9{n:05d}{last4}"


def _control_for(gid: str) -> str:
    return "SYNCNGUIDED" + gid.replace("-", "")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _swap_identity(text: str, src: dict, dst: dict) -> str:
    """Replace the source letter's consumer name, address and account last 4 with the target's."""
    sc, dc = src["acdv"]["consumer"], dst["acdv"]["consumer"]
    pairs = [(sc["first_name"], dc["first_name"]), (sc["last_name"], dc["last_name"]),
             (src["acdv"]["account_number"][-4:], dst["acdv"]["account_number"][-4:])]
    sa, da = sc.get("address") or {}, dc.get("address") or {}
    pairs += [(sa.get(k), da.get(k)) for k in ("line1", "city", "zip") if sa.get(k) and da.get(k)]
    for old, new in pairs:
        text = text.replace(old, new)
    return text


def _load_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def build_fixture(src_dir: Path) -> tuple[list[dict], list[dict]]:
    """(envelopes, sor_accounts) for the pack, in PACK order. Dates are placeholders until seeding."""
    acdvs = {e["case_id"]: e for e in _load_jsonl(Path(src_dir) / "acdvs.jsonl")}
    sor = {a["account_number"]: a for a in _load_jsonl(Path(src_dir) / "sor_accounts.jsonl")}
    envs, accounts, seen = [], [], set()
    for g in PACK:
        src = acdvs[SRC_PREFIX + g.source]
        env = copy.deepcopy(src)
        acct_src = acdvs[SRC_PREFIX + g.account_from]["acdv"]["account_number"]
        new_acct = _account_for(g.gid, acct_src[-4:])
        a = env["acdv"]
        a["account_number"] = new_acct
        a["control_number"] = _control_for(g.gid)
        if g.letter_from:
            donor = acdvs[SRC_PREFIX + g.letter_from]
            text = _swap_identity(donor["acdv"]["attachments"][0]["extracted_text"], donor, src)
            att = copy.deepcopy(donor["acdv"]["attachments"][0])
            att.update(extracted_text=text, sha256=_sha(text))
            a["attachments"] = [att]
            a["free_text"] = donor["acdv"].get("free_text")
        env["case_id"] = f"GUIDED-{g.gid}"
        env["fixture_meta"] = {"guided_id": g.gid, "pack_version": PACK_VERSION, "source_case": src["case_id"],
                               "title": g.title, "description": g.description,
                               "due_business_days": g.due_business_days, "days_earlier": g.days_earlier}
        envs.append(env)
        if new_acct not in seen:
            acc = copy.deepcopy(sor[acct_src])
            acc["account_number"] = new_acct
            accounts.append(acc)
            seen.add(new_acct)
    return envs, accounts


def _furnishing_for(src_dir: Path, envs: list[dict], accounts: list[dict]) -> list[dict]:
    """R-55: each guided account takes the furnishing record of the background account it was copied
    from (same cycles), renamed; the guided ACDV's bureau is always among the CRAs furnished."""
    src = {r["account_number"]: r for r in _load_jsonl(Path(src_dir) / "sor_furnishing.jsonl")}
    acdvs = {e["case_id"]: e for e in _load_jsonl(Path(src_dir) / "acdvs.jsonl")}
    origin = {_account_for(g.gid, acdvs[SRC_PREFIX + g.account_from]["acdv"]["account_number"][-4:]):
              acdvs[SRC_PREFIX + g.account_from]["acdv"]["account_number"] for g in PACK}
    sending: dict[str, set] = {}
    for e in envs:
        sending.setdefault(e["acdv"]["account_number"], set()).add(e["acdv"]["cra"])
    out = []
    for a in accounts:
        r = copy.deepcopy(src[origin[a["account_number"]]])
        r["account_number"] = a["account_number"]
        r["furnished_to"] = sorted(set(r["furnished_to"]) | sending.get(a["account_number"], set()))
        out.append(r)
    return out


def write_fixture(out_dir: Path = FIXTURE_DIR, src_dir: Path | None = None) -> None:
    src_dir = src_dir or FIXTURE_DIR.parent / SRC_FIXTURE
    envs, accounts = build_fixture(src_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    furn = _furnishing_for(src_dir, envs, accounts)  # R-55
    for name, rows in (("acdvs.jsonl", envs), ("sor_accounts.jsonl", accounts), ("sor_furnishing.jsonl", furn)):
        with (out_dir / name).open("w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True) + "\n")


# ----------------------------------------------------------------------------- seeding
def _dated(env: dict, received: date) -> dict:
    from disputes.intake.clock import add_business_days
    e = copy.deepcopy(env)
    meta = e["fixture_meta"]
    e["acdv"]["date_received"] = received.isoformat()
    e["acdv"]["response_due_date"] = add_business_days(received, meta["due_business_days"]).isoformat()
    return e


def _label(conn, *, tenant_id: str, case_id: str, gid: str, title: str, description: str) -> None:
    conn.execute(
        "INSERT INTO case_labels (case_id, tenant_id, label, label_key, title, description) "
        "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (case_id) DO NOTHING",
        (case_id, tenant_id, LABEL_GUIDED, gid, title, description))


def has_guided(conn, tenant_id: str) -> bool:
    return conn.execute("SELECT 1 FROM case_labels WHERE tenant_id = %s AND label = %s LIMIT 1",
                        (tenant_id, LABEL_GUIDED)).fetchone() is not None


def seed_guided(conn, *, tenant_id: str, now: datetime | None = None, cfg=None, fixture_dir: Path = FIXTURE_DIR,
                approver_id: str = SEED_ACTOR) -> dict:
    """Process the pack into `tenant_id`. Returns {gid: case_id} (empty if already seeded)."""
    from disputes.agents.llm import make_client
    from disputes.config import settings
    from disputes.contracts_bridge import MockSystemOfRecord, StubResponseSink, acdv_to_dispute
    from disputes.domain import Role
    from disputes.intake.clock import zone
    from disputes.web import actions as act
    from disputes.workflow.effective_config import effective_config
    from disputes.workflow.pipeline import default_deps, process_dispute

    st = settings()
    cfg = cfg or effective_config(conn)
    if cfg.mode != "synthetic":
        raise RuntimeError("guided pack refused: mode is not synthetic")
    if has_guided(conn, tenant_id):
        return {}
    now = now or datetime.now(zone())
    today = now.astimezone(zone()).date()
    deps = default_deps(MockSystemOfRecord(fixture_dir / "sor_accounts.jsonl"), make_client(st.llm_backend, cfg), cfg)
    row = conn.execute("SELECT user_id, role, display_name FROM users WHERE user_id = %s", (approver_id,)).fetchone()
    if row is None:
        raise RuntimeError(f"guided pack needs the demo user {approver_id} (run seed-demo first)")
    approver = act.Actor(row["user_id"], Role(row["role"]), row["display_name"])
    out: dict[str, str] = {}
    for env in _load_jsonl(fixture_dir / "acdvs.jsonl"):
        meta = env["fixture_meta"]
        received = today - timedelta(days=meta["days_earlier"])
        as_of = now if not meta["days_earlier"] else datetime.combine(received, time(10, 0), tzinfo=zone())
        dispute = acdv_to_dispute(_dated(env, received), tenant_id=tenant_id)
        res = process_dispute(conn, tenant_id=tenant_id, dispute=dispute, deps=deps, cfg=cfg, now=as_of)
        if res.case_id is None:
            raise RuntimeError(f"guided {meta['guided_id']} was treated as a duplicate")
        with conn.transaction():
            _label(conn, tenant_id=tenant_id, case_id=res.case_id, gid=meta["guided_id"], title=meta["title"],
                   description=meta["description"])
        if meta["guided_id"] == "G7-PRIOR":
            act.open_case(conn, tenant_id=tenant_id, case_id=res.case_id, actor=approver)
            act.approve(conn, tenant_id=tenant_id, case_id=res.case_id, actor=approver, sink=StubResponseSink(),
                        cfg=cfg)
        out[meta["guided_id"]] = res.case_id
    return out


if __name__ == "__main__":  # regenerate the committed fixture: python -m disputes.demo.guided
    write_fixture()
    print(f"wrote {FIXTURE_DIR}")
