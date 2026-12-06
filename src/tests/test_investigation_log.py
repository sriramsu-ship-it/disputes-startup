"""R-54 investigation log: AC-54.1 to AC-54.7 (docs/product/roadmap-2026-12.md)."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from disputes import reference
from disputes.agents.llm import OfflineLlmClient
from disputes.audit.verify import verify_all
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.investigation import log as inv
from disputes.rules import gate
from disputes.web import actions as act
from disputes.web import casedata as cd
from disputes.web import export
from disputes.workflow import pipeline
from test_agents_helpers import FIXTURES
from test_web_support import A, actor, case, seeded, sink  # noqa: F401


def _envs():
    return [json.loads(l) for l in (FIXTURES / "acdvs.jsonl").read_text().splitlines() if l.strip()]


def _run(conn, tenant, env, *, deps=None, cfg=None, dispute=None):
    cfg = cfg or defaults()
    deps = deps or pipeline.default_deps(MockSystemOfRecord(FIXTURES / "sor_accounts.jsonl"), OfflineLlmClient(), cfg)
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    return pipeline.process_dispute(conn, tenant_id=tenant, dispute=dispute or acdv_to_dispute(env), deps=deps,
                                    cfg=cfg, now=now)


@pytest.fixture(scope="module")
def ordered_envs():
    envs = _envs()
    return [envs[i] for i in sorted(range(len(envs)), key=lambda i: (envs[i]["fixture_meta"]["ingest_date"], i))]


# ---------------------------------------------------------------- AC-54.1 and AC-54.6
def test_every_draft_ready_case_has_its_required_steps_and_the_chain_verifies(conn, tenant, ordered_envs):
    cfg = defaults()
    deps = pipeline.default_deps(MockSystemOfRecord(FIXTURES / "sor_accounts.jsonl"), OfflineLlmClient(), cfg)
    ready = 0
    for env in ordered_envs:
        res = _run(conn, tenant, env, deps=deps, cfg=cfg)
        if res.case_id is None:
            continue
        c = repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)
        steps = inv.steps_for(conn, tenant_id=tenant, case_id=res.case_id)
        assert [s["seq"] for s in steps] == list(range(1, len(steps) + 1))
        if c["state"] != "DRAFT_READY":
            continue
        ready += 1
        b = cd.load_bundle(conn, tenant_id=tenant, case_id=res.case_id)
        assert cd.missing_steps(b) == [], (res.case_id, cd.missing_steps(b))
    conn.commit()
    assert ready >= 50                                   # the fixture set reaches DRAFT_READY often enough
    rep = verify_all(conn)
    assert rep["ok"], rep
    ev = conn.execute("SELECT tenant_id FROM audit_events WHERE event_type = 'INVESTIGATION_STEP'").fetchall()
    assert ev and all(r["tenant_id"] == tenant for r in ev)


# ---------------------------------------------------------------- AC-54.2
def test_sor_account_not_found_logs_not_found_and_escalates(conn, tenant, ordered_envs):
    labels = [json.loads(l) for l in (FIXTURES / "labels.jsonl").read_text().splitlines() if l.strip()]
    verify_ids = {lab["case_id"] for lab in labels if lab["gold"]["outcome"] == "VERIFIED_AS_REPORTED"}
    env = next(e for e in ordered_envs if e["case_id"] in verify_ids)  # would VERIFY with its real account
    d = acdv_to_dispute(env)
    d = replace(d, account_number="SYNACCT9999999999", raw_payload_sha256="f" * 64,
                control_number=(d.control_number or "X") + "-NOACCT")
    res = _run(conn, tenant, env, dispute=d)
    conn.commit()
    c = repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)
    steps = {s["step_type"]: s for s in inv.steps_for(conn, tenant_id=tenant, case_id=res.case_id)}
    if "SOR_ACCOUNT" in steps:                           # the case reached investigation
        assert steps["SOR_ACCOUNT"]["result"] == "NOT_FOUND"
        assert c["state"] == "ESCALATED" and "EVIDENCE_MISSING" in (c["escalation_reasons"] or [])
    assert c["proposed_outcome"] != "VERIFIED_AS_REPORTED"
    assert "SOR_ACCOUNT" in steps, f"case went {c['state']} {c['escalation_reasons']} before the SoR lookup"


# ---------------------------------------------------------------- AC-54.3 and AC-54.7
def _open(conn, cid):
    act.open_case(conn, tenant_id=A, case_id=cid, actor=actor("u-spec"))
    conn.commit()


def test_approve_blocked_until_a_manual_check_covers_the_missing_step(conn, seeded, sink):
    case(conn, "M1", "verify", skip_steps=("NOTES_FREE_TEXT",))
    _open(conn, "M1")
    with pytest.raises(act.ActionError) as e:
        act.approve(conn, tenant_id=A, case_id="M1", actor=actor("u-spec"), sink=sink)
    conn.rollback()
    assert "Servicing notes (free text)" in str(e.value) and "Required step not recorded" in str(e.value)
    act.add_manual_step(conn, tenant_id=A, case_id="M1", actor=actor("u-spec"), source="CLIENT_SERVICING",
                        result="NOT_FOUND", text="Checked servicing notes by phone: none on file.",
                        covers_step_type="NOTES_FREE_TEXT")
    conn.commit()
    row = act.approve(conn, tenant_id=A, case_id="M1", actor=actor("u-spec"), sink=sink)
    conn.commit()
    assert row["state"] in ("SUBMITTED_STUB", "AWAITING_SECOND_APPROVAL")
    types = [e["event_type"] for e in repo.audit_events_for_case(conn, tenant_id=A, case_id="M1")]
    assert "INVESTIGATION_STEP" in types and types.count("REVIEW_ACTION") >= 2
    reviews = [e["payload"] for e in repo.audit_events_for_case(conn, tenant_id=A, case_id="M1")
               if e["event_type"] == "REVIEW_ACTION"]
    actions = json.dumps(reviews)
    assert "MANUAL_CHECK" in actions and "APPROVE" in actions


@pytest.mark.parametrize("covers", [None, "SOR_ACCOUNT"])
def test_manual_check_without_the_missing_type_does_not_clear_it(conn, seeded, sink, covers):
    case(conn, "M2", "verify", skip_steps=("NOTES_FREE_TEXT",))
    _open(conn, "M2")
    act.add_manual_step(conn, tenant_id=A, case_id="M2", actor=actor("u-spec"), source="OTHER",
                        result="FOUND", text="Looked at something else entirely.", covers_step_type=covers)
    conn.commit()
    b = cd.load_bundle(conn, tenant_id=A, case_id="M2")
    assert [m["step_type"] for m in cd.missing_steps(b)] == ["NOTES_FREE_TEXT"]
    with pytest.raises(act.ActionError):
        act.approve(conn, tenant_id=A, case_id="M2", actor=actor("u-spec"), sink=sink)
    conn.rollback()


def test_manual_step_validation_and_roles(conn, seeded):
    case(conn, "M3", "verify", skip_steps=("NOTES_FREE_TEXT",))
    _open(conn, "M3")
    ok = dict(tenant_id=A, case_id="M3", source="OTHER", result="FOUND", text="A long enough description.")
    with pytest.raises(act.ActionForbidden):
        act.add_manual_step(conn, actor=actor("u-aud"), **ok)
    conn.rollback()
    for bad in ({"source": "EMAIL"}, {"result": "MAYBE"}, {"text": "short"}, {"covers_step_type": "MANUAL_CHECK"},
                {"evidence_ids": ("EV-NOPE",)}):
        with pytest.raises(act.ActionError):
            act.add_manual_step(conn, actor=actor("u-spec"), **(ok | bad))
        conn.rollback()
    with pytest.raises(inv.StepError):
        inv.record(conn, tenant_id=A, case_id="M3", step_type="SOR_ACCOUNT", source="x", action="x",
                   result="FOUND", covers_step_type="SOR_ACCOUNT")
    conn.rollback()


def test_steps_are_insert_only(conn, seeded):
    case(conn, "M4", "verify")
    with pytest.raises(Exception):
        conn.execute("UPDATE investigation_steps SET result = 'FOUND' WHERE case_id = 'M4'")
    conn.rollback()
    with pytest.raises(Exception):
        conn.execute("DELETE FROM investigation_steps WHERE case_id = 'M4'")
    conn.rollback()


# ---------------------------------------------------------------- AC-54.4
def test_export_lists_steps_in_order_with_results_and_evidence(conn, seeded):
    case(conn, "X1", "modify")
    out = export.build_export(conn, tenant_id=A, case_id="X1")
    steps = out["investigation"]["steps"]
    assert [s["seq"] for s in steps] == sorted(s["seq"] for s in steps)
    by = {s["step_type"]: s for s in steps}
    # G5: which sources were checked and what each showed, from the export alone
    assert by["SOR_ACCOUNT"]["result"] == "FOUND" and by["SOR_ACCOUNT"]["evidence_ids"] == ["EV-ACCOUNT"]
    assert by["RULE_EVALUATION"]["result"] == "MISMATCH"
    assert all(s["source"] and s["result"] in inv.RESULTS for s in steps)
    assert out["investigation"]["missing"] == []


# ---------------------------------------------------------------- AC-54.5
def test_checklist_table_is_r35_unverified_and_live_mode_refuses_it():
    t = reference.load(inv.TABLE)
    assert t["verified"] is False and t["source"]
    with pytest.raises(gate.UnverifiedTables) as e:
        gate.check_tables(defaults().with_overrides(mode="live"))
    assert inv.TABLE in str(e.value)


def test_skipping_a_step_type_needs_two_admins_and_is_audited(conn, seeded, sink):
    from disputes.web import configsvc
    from disputes.web.auth import load_principal
    case(conn, "K1", "verify", skip_steps=("NOTES_FREE_TEXT",))
    a1, a2 = load_principal(conn, "u-admin"), load_principal(conn, "u-admin2")
    req = configsvc.propose_change(conn, actor=a1, key="investigation_checklist_skip", raw_value="NOTES_FREE_TEXT",
                                   reason="pilot client keeps no free-text notes")
    conn.commit()
    assert configsvc.effective_config(conn).investigation_checklist_skip == ""
    with pytest.raises(configsvc.ConfigForbidden):
        configsvc.decide_change(conn, actor=a1, request_id=req["request_id"], approve=True)
    conn.rollback()
    configsvc.decide_change(conn, actor=a2, request_id=req["request_id"], approve=True)
    conn.commit()
    cfg = configsvc.effective_config(conn)
    assert cfg.investigation_checklist_skip == "NOTES_FREE_TEXT"
    b = cd.load_bundle(conn, tenant_id=A, case_id="K1")
    assert cd.missing_steps(b, checklist_skip=cfg.investigation_checklist_skip) == []
    n = conn.execute("SELECT count(*) AS n FROM audit_events WHERE payload::text LIKE '%investigation_checklist_skip%'"
                     ).fetchone()["n"]
    assert n >= 2                                        # proposal and approval are both in the audit chain


# ---------------------------------------------------------------- PM follow-up: no attachments
def test_no_attachments_is_not_applicable_counts_as_recorded_and_does_not_block(conn, tenant, ordered_envs):
    env = ordered_envs[0]
    d = acdv_to_dispute(env)
    d = replace(d, attachments=(), raw_payload_sha256="e" * 64, control_number=(d.control_number or "X") + "-NOATT")
    res = _run(conn, tenant, env, dispute=d)
    conn.commit()
    steps = [s for s in inv.steps_for(conn, tenant_id=tenant, case_id=res.case_id) if s["step_type"] == "ATTACHMENT"]
    assert [(s["result"], s["detail"]) for s in steps] == [("NOT_APPLICABLE", "no attachments")]
    b = cd.load_bundle(conn, tenant_id=tenant, case_id=res.case_id)
    assert "ATTACHMENT" in inv.recorded_types(b.steps)
    assert "ATTACHMENT" not in [m["step_type"] for m in cd.missing_steps(b)]
    assert not any("ATTACHMENT" in x or "Attachment" in x
                   for x in cd.approval_blockers(b, narrative_max_words=defaults().narrative_max_words))


def test_export_uses_the_approved_checklist_skip(conn, seeded):
    from disputes.web import configsvc
    from disputes.web.auth import load_principal
    case(conn, "K2", "verify", skip_steps=("NOTES_FREE_TEXT",))
    assert [m["step_type"] for m in export.build_export(conn, tenant_id=A, case_id="K2")["investigation"]["missing"]] \
        == ["NOTES_FREE_TEXT"]
    req = configsvc.propose_change(conn, actor=load_principal(conn, "u-admin"), key="investigation_checklist_skip",
                                   raw_value="NOTES_FREE_TEXT", reason="pilot client keeps no free-text notes")
    configsvc.decide_change(conn, actor=load_principal(conn, "u-admin2"), request_id=req["request_id"], approve=True)
    conn.commit()
    ex = export.build_export(conn, tenant_id=A, case_id="K2")["investigation"]
    assert ex["missing"] == [] and "placeholder, not verified" in ex["table_note"]
