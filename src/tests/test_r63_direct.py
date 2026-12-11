"""R-63 direct-dispute intake and R-66 item 3 cross-channel duplicate match. ALL DATA SYNTHETIC (synthgen.direct
and the committed direct_v1 pack). AC-63.1, AC-63.2, AC-63.3, PM rulings 2026-12-08 (1) and (2)."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timezone

import psycopg
import pytest

from disputes import direct_cases as dc
from disputes import reference
from disputes.agents.llm import OfflineLlmClient
from disputes.audit.verify import verify_all
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, envelope_to_dispute
from disputes.db import repo
from disputes.domain import ArtifactKind
from disputes.intake import direct as dd
from disputes.intake.validate import validate_dispute
from disputes.workflow import pipeline
from synthgen import direct as sd
from test_web_support import A, seeded  # noqa: F401

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
RECEIVED = date(2026, 12, 2)


def _run(conn, tmp_path, built: dict, now=NOW, cfg=None):
    cfg = cfg or defaults()
    sor = tmp_path / "sor.jsonl"
    with sor.open("a", encoding="utf-8") as f:
        for a in built["accounts"]:
            f.write(json.dumps(a) + "\n")
    deps = pipeline.default_deps(MockSystemOfRecord(sor), OfflineLlmClient(), cfg)
    out = []
    for env in built["envelopes"]:
        out.append(pipeline.process_dispute(conn, tenant_id=A, dispute=envelope_to_dispute(env, tenant_id=A),
                                            deps=deps, cfg=cfg, now=now))
    conn.commit()
    return out


def _events(conn, case_id, kind=None):
    rows = conn.execute("SELECT event_type, payload FROM audit_events WHERE tenant_id = %s AND case_id = %s "
                        "ORDER BY event_id", (A, case_id)).fetchall()
    return [r for r in rows if kind is None or r["event_type"] == kind]


# ---------------------------------------------------------------- pure: mapper, validation, due date
def test_direct_mapper_needs_no_acdv_fields():
    env = sd.build_variant("standard")["envelopes"][0]
    d = envelope_to_dispute(env, tenant_id=A)
    assert d.channel == "DIRECT" and d.cra is None and d.response_due_date is None and d.dispute_codes == ()
    assert d.intake_route == "MAIL_SCAN" and d.consumer_contact["name"] and d.consumer_contact["phone"]
    assert validate_dispute(d) == ((), ())


def test_direct_validation_only_rejects_unusable_received_date():
    env = sd.build_variant("malformed_date")["envelopes"][0]
    esc, errs = validate_dispute(envelope_to_dispute(env, tenant_id=A))
    assert [e.value for e in esc] == ["INTAKE_INVALID"] and "date_received" in errs[0]
    env2 = sd.build_variant("standard")["envelopes"][0]
    env2["direct"].update(account_number=None, consumer={})      # sufficiency is R-64, never an intake rejection
    assert validate_dispute(envelope_to_dispute(env2, tenant_id=A)) == ((), ())


def test_due_date_from_versioned_table():
    t = reference.load("direct_dispute_deadlines")
    assert t["verified"] is False and "1022.43" in t["source"]
    due, rule = dd.due_date(RECEIVED)
    assert due == date(2026, 12, 31)          # DAY_ONE_IS_RECEIPT: received is day 1 of 30
    assert rule["table"] == "direct_dispute_deadlines" and rule["version"] == t["table_version"]
    assert rule["verified"] is False
    alt = json.loads(json.dumps(t))
    next(e for e in alt["entries"] if e["key"] == "day_count")["value"] = "DAY_AFTER_RECEIPT"
    assert dd.due_date(RECEIVED, alt)[0] == date(2027, 1, 1)
    bad = json.loads(json.dumps(t))
    next(e for e in bad["entries"] if e["key"] == "period_days")["value"] = "30"
    with pytest.raises(dd.DeadlineTableError):
        dd.due_date(RECEIVED, bad)
    assert dd.explain(rule) == "placeholder 30 days, received date counted as day 1, not verified"


def test_cross_channel_match_rules():
    prior = [{"case_id": "P1", "channel": "ACDV", "categories": ["PAYMENT_HISTORY"], "date_received": date(2026, 9, 3)},
             {"case_id": "P2", "channel": "DIRECT", "categories": ["PAYMENT_HISTORY"], "date_received": date(2026, 12, 1)},
             {"case_id": "P3", "channel": "ACDV", "categories": ["BALANCE"], "date_received": date(2026, 12, 1)},
             {"case_id": "P4", "channel": "ACDV", "categories": [], "date_received": date(2026, 12, 1)},
             {"case_id": "P5", "channel": "ACDV", "categories": ["PAYMENT_HISTORY"], "date_received": date(2027, 1, 5)}]
    hits = dc.cross_channel_matches(channel="DIRECT", received=RECEIVED, categories={"PAYMENT_HISTORY"},
                                    prior_cases=prior, window_days=90)
    assert [h["case"]["case_id"] for h in hits] == ["P5", "P1"]     # 34 and 90 days (inclusive, either order)
    assert dc.cross_channel_matches(channel="DIRECT", received=RECEIVED, categories={"PAYMENT_HISTORY"},
                                    prior_cases=prior, window_days=89)[0]["case"]["case_id"] == "P5"
    assert dc.cross_channel_matches(channel="REG_V", received=RECEIVED, categories={"PAYMENT_HISTORY"},
                                    prior_cases=prior, window_days=90) == []


def test_generator_labels_cover_required_variants():
    g = sd.generate()
    assert {l["variant"] for l in g["labels"]} >= {"insufficient", "duplicate_of_acdv", "credit_repair", "identity_theft"}
    assert all(e["synthetic"] for e in g["envelopes"]) and all(l["synthetic"] for l in g["labels"])
    assert sd.generate() == g                                      # deterministic


# ---------------------------------------------------------------- pipeline: AC-63.1, AC-63.2, ruling (2)
def test_ac_63_1_direct_case_due_date_and_table_version(conn, seeded, tmp_path):
    res = _run(conn, tmp_path, sd.build_variant("standard", received=RECEIVED))[0]
    c = repo.get_case(conn, tenant_id=A, case_id=res.case_id)
    assert c["channel"] == "DIRECT" and c["intake_route"] == "MAIL_SCAN" and c["cra"] is None
    assert c["response_due_date"] == date(2026, 12, 31)
    ev = _events(conn, res.case_id, "INTAKE_VALIDATED")[0]["payload"]
    t = reference.load("direct_dispute_deadlines")
    assert ev["due_date_rule"]["version"] == t["table_version"] and ev["due_date_rule"]["verified"] is False
    assert "R-63.DUE_DATE" in ev["rule_ids"]
    assert _events(conn, res.case_id, "CASE_CREATED")[0]["payload"]["intake_route"] == "MAIL_SCAN"
    assert res.state == "DRAFT_READY" and c["categories"] == ["PAYMENT_HISTORY"]   # no code-vs-letter conflict
    assert verify_all(conn)["ok"]


def test_malformed_received_date_escalates_without_guessing(conn, seeded, tmp_path):
    res = _run(conn, tmp_path, sd.build_variant("malformed_date"))[0]
    c = repo.get_case(conn, tenant_id=A, case_id=res.case_id)
    assert res.state == "ESCALATED" and "INTAKE_INVALID" in c["escalation_reasons"] and c["response_due_date"] is None


def test_ac_63_2_cross_channel_link_both_directions(conn, seeded, tmp_path):
    acdv_res, direct_res = _run(conn, tmp_path, sd.build_variant("duplicate_of_acdv", received=RECEIVED))
    links = dc.links_for(conn, tenant_id=A, case_id=direct_res.case_id)
    assert [(l["kind"], l["other_case_id"]) for l in links] == [("CROSS_CHANNEL", acdv_res.case_id)]
    back = dc.links_for(conn, tenant_id=A, case_id=acdv_res.case_id)
    assert [l["other_case_id"] for l in back] == [direct_res.case_id]
    assert links[0]["basis"]["days_apart"] == 12 and links[0]["basis"]["shared_categories"] == ["PAYMENT_HISTORY"]
    for cid in (acdv_res.case_id, direct_res.case_id):
        assert len(_events(conn, cid, "CROSS_CHANNEL_LINKED")) == 1
    with pytest.raises(psycopg.Error):                               # insert-only
        conn.execute("DELETE FROM case_links")
    conn.rollback()


def test_cross_channel_window_is_config(conn, seeded, tmp_path):
    cfg = replace(defaults(), cross_channel_window_days=5)
    _a, d = _run(conn, tmp_path, sd.build_variant("duplicate_of_acdv", received=RECEIVED), cfg=cfg)
    assert dc.links_for(conn, tenant_id=A, case_id=d.case_id) == []


def _confirm(conn, case_id, actor="u-spec"):
    from disputes.domain import Role
    row = dc.confirm_attach(conn, tenant_id=A, case_id=case_id, actor_id=actor, role=Role.SPECIALIST)
    conn.commit()
    return row


def test_follow_up_before_close_is_proposed_not_attached(conn, seeded, tmp_path):
    """PM ruling 2026-12-11 (3): the letter stays its own case, linked PROPOSED_ATTACH; nothing attaches until a
    SPECIALIST or SUPERVISOR confirms; confirmation is audited on both chains and the new case stays open."""
    from disputes.domain import Role
    first, reply = _run(conn, tmp_path, sd.build_variant("follow_up_open", received=RECEIVED))
    assert reply.case_id != first.case_id and reply.state not in ("CORRESPONDENCE_ATTACHED", "DUPLICATE_IGNORED")
    assert conn.execute("SELECT count(*) AS n FROM cases WHERE tenant_id = %s", (A,)).fetchone()["n"] == 2
    assert [(l["kind"], l["other_case_id"]) for l in dc.links_for(conn, tenant_id=A, case_id=reply.case_id)] == [
        ("PROPOSED_ATTACH", first.case_id)]
    assert len(_events(conn, first.case_id, "ATTACH_PROPOSED")) == 1 == len(_events(conn, reply.case_id, "ATTACH_PROPOSED"))
    fu = _events(conn, reply.case_id, "CASE_CREATED")[0]["payload"]["follow_up"]
    assert fu["matched"] is True and fu["proposed"] == "ATTACH"
    assert dc.correspondence_for(conn, tenant_id=A, case_id=first.case_id) == []          # not attached yet
    for bad in (Role.AUDITOR, Role.ADMIN):
        with pytest.raises(dc.DirectForbidden):
            dc.confirm_attach(conn, tenant_id=A, case_id=reply.case_id, actor_id="u-x", role=bad)
    with pytest.raises(dc.DirectError):                                                    # only the follow-up case
        dc.confirm_attach(conn, tenant_id=A, case_id=first.case_id, actor_id="u-spec", role=Role.SPECIALIST)
    conn.rollback()
    before = repo.get_case(conn, tenant_id=A, case_id=reply.case_id)["state"]
    _confirm(conn, reply.case_id)
    items = dc.correspondence_for(conn, tenant_id=A, case_id=first.case_id)
    assert len(items) == 1 and items[0]["intake_route"] == "UPLOAD" and items[0]["opened_at"] is None
    assert items[0]["source_case_id"] == reply.case_id and items[0]["attached_by"] == "u-spec"
    assert len(_events(conn, first.case_id, "CORRESPONDENCE_RECEIVED")) == 1
    for cid in (first.case_id, reply.case_id):
        ev = _events(conn, cid, "ATTACH_CONFIRMED")
        assert len(ev) == 1 and ev[0]["payload"]["follow_up_case_id"] == reply.case_id
    assert repo.get_case(conn, tenant_id=A, case_id=reply.case_id)["state"] == before    # never swallowed
    with pytest.raises(dc.DirectError):                                                    # once
        dc.confirm_attach(conn, tenant_id=A, case_id=reply.case_id, actor_id="u-sup1", role=Role.SUPERVISOR)
    conn.rollback()
    dc.open_correspondence(conn, tenant_id=A, case_id=first.case_id, corr_id=items[0]["corr_id"], actor_id="u-spec",
                           role=Role.SPECIALIST)
    dc.open_correspondence(conn, tenant_id=A, case_id=first.case_id, corr_id=items[0]["corr_id"], actor_id="u-sup",
                           role=Role.SUPERVISOR)
    conn.commit()
    assert len(_events(conn, first.case_id, "CORRESPONDENCE_OPENED")) == 1      # first opening only
    with pytest.raises(psycopg.Error):
        conn.execute("UPDATE case_correspondence SET portal_text = 'x'")
    conn.rollback()
    assert verify_all(conn)["ok"]


def test_confirm_attach_refused_once_the_earlier_case_closed(conn, seeded, tmp_path):
    from disputes.domain import Role
    first, reply = _run(conn, tmp_path, sd.build_variant("follow_up_open", received=RECEIVED))
    conn.execute("ALTER TABLE cases DISABLE TRIGGER USER")
    conn.execute("UPDATE cases SET state = 'APPROVED' WHERE case_id = %s", (first.case_id,))
    conn.execute("ALTER TABLE cases ENABLE TRIGGER USER")
    conn.commit()
    with pytest.raises(dc.DirectError, match="closed"):
        dc.confirm_attach(conn, tenant_id=A, case_id=reply.case_id, actor_id="u-spec", role=Role.SPECIALIST)
    conn.rollback()
    assert dc.correspondence_for(conn, tenant_id=A, case_id=first.case_id) == []


def test_follow_up_after_close_opens_linked_case(conn, seeded, tmp_path):
    b = sd.build_variant("follow_up_open", received=RECEIVED)
    first = _run(conn, tmp_path, {"envelopes": b["envelopes"][:1], "accounts": b["accounts"]})[0]
    conn.execute("ALTER TABLE cases DISABLE TRIGGER USER")      # test shortcut: mark the first case closed
    conn.execute("UPDATE cases SET state = 'APPROVED' WHERE case_id = %s", (first.case_id,))
    conn.execute("ALTER TABLE cases ENABLE TRIGGER USER")
    conn.commit()
    reply = _run(conn, tmp_path, {"envelopes": b["envelopes"][1:], "accounts": []})[0]
    assert reply.case_id != first.case_id
    links = dc.links_for(conn, tenant_id=A, case_id=reply.case_id)
    assert [(l["kind"], l["other_case_id"]) for l in links] == [("FOLLOW_UP_AFTER_CLOSE", first.case_id)]
    assert _events(conn, reply.case_id, "CASE_CREATED")[0]["payload"]["follow_up"]["matched"] is True


def test_follow_up_to_other_account_is_not_attached(conn, seeded, tmp_path):
    b = sd.build_variant("follow_up_open", received=RECEIVED)
    b["envelopes"][1]["direct"]["account_number"] = "SYNACCT0000000001"
    first, reply = _run(conn, tmp_path, b)
    assert reply.case_id != first.case_id and dc.links_for(conn, tenant_id=A, case_id=reply.case_id) == []
    fu = _events(conn, reply.case_id, "CASE_CREATED")[0]["payload"]["follow_up"]
    assert fu["matched"] is False and "different account" in fu["why_not"]


def test_identity_theft_letter_routes_to_fraud(conn, seeded, tmp_path):
    res = _run(conn, tmp_path, sd.build_variant("identity_theft"))[0]
    c = repo.get_case(conn, tenant_id=A, case_id=res.case_id)
    assert c["channel"] == "DIRECT" and "ID_FRAUD_SUSPECTED" in c["escalation_reasons"]


def test_extension_recorded_once_by_a_person_with_table_version(conn, seeded, tmp_path):
    from disputes.domain import Role
    first, reply = _run(conn, tmp_path, sd.build_variant("follow_up_open", received=RECEIVED))
    _confirm(conn, reply.case_id)
    corr = dc.correspondence_for(conn, tenant_id=A, case_id=first.case_id)[0]
    with pytest.raises(dc.DirectForbidden):
        dc.record_extension(conn, tenant_id=A, case_id=first.case_id, corr_id=corr["corr_id"],
                            reason="bank statement shows on-time payment", actor_id="u-aud", role=Role.AUDITOR,
                            cfg=defaults(), now=NOW)
    with pytest.raises(dc.DirectError):
        dc.record_extension(conn, tenant_id=A, case_id=first.case_id, corr_id=corr["corr_id"], reason="short",
                            actor_id="u-spec", role=Role.SPECIALIST, cfg=defaults(), now=NOW)
    c = dc.record_extension(conn, tenant_id=A, case_id=first.case_id, corr_id=corr["corr_id"],
                            reason="bank statement shows on-time payment", actor_id="u-spec", role=Role.SPECIALIST,
                            cfg=defaults(), now=NOW)
    conn.commit()
    assert c["response_due_date"] == date(2027, 1, 15)                 # 31 Dec + 15 (placeholder)
    ev = _events(conn, first.case_id, "DUE_DATE_EXTENDED")[0]["payload"]
    assert ev["old_due_date"] == "2026-12-31" and ev["version"] and ev["verified"] is False
    with pytest.raises(dc.DirectError):
        dc.record_extension(conn, tenant_id=A, case_id=first.case_id, corr_id=corr["corr_id"],
                            reason="bank statement shows on-time payment", actor_id="u-sup1", role=Role.SUPERVISOR,
                            cfg=defaults(), now=NOW)
    conn.rollback()
