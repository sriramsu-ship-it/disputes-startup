"""R-63 / R-66 item 3 web surfaces on the committed direct_v1 demo pack (real pipeline, offline letter reader).
AC-63.3 channel on queue, case view, portal and export; ruling (1) contact block; UX-66.3a/b banner and compare;
ruling (2) correspondence opening. ALL DATA SYNTHETIC."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from disputes import direct_cases as dc
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, envelope_to_dispute
from disputes.agents.llm import OfflineLlmClient
from disputes.db import repo
from disputes.demo import direct as demo_direct
from disputes.workflow import pipeline
from test_web_support import A, app_factory, csrf_of, login, seeded  # noqa: F401

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
Q = f"/ops/t/{A}"


@pytest.fixture
def pack(conn, seeded):
    out = demo_direct.seed_direct(conn, tenant_id=A, now=NOW, cfg=defaults())
    conn.commit()
    return out


def _contact(conn, cid):
    return repo.latest_artifact(conn, tenant_id=A, case_id=cid, kind="dispute")["data"]["consumer_contact"]


def test_committed_direct_fixture_matches_a_fresh_build():
    from synthgen.direct import build_demo_fixture
    envs, accts = build_demo_fixture()
    for name, rows in (("envelopes.jsonl", envs), ("sor_accounts.jsonl", accts)):
        committed = [json.loads(l) for l in (demo_direct.FIXTURE_DIR / name).read_text().splitlines() if l.strip()]
        assert committed == json.loads(json.dumps(rows)), name
    assert all(e["synthetic"] for e in envs) and all(a["account_number"].startswith("SYNACCT8") for a in accts)


def test_seed_pack_one_direct_and_one_pair(conn, pack):
    assert set(pack) == {"D1", "D2-ACDV", "D2"}
    assert repo.get_case(conn, tenant_id=A, case_id=pack["D1"])["channel"] == "DIRECT"
    assert [l["other_case_id"] for l in dc.links_for(conn, tenant_id=A, case_id=pack["D2"])] == [pack["D2-ACDV"]]
    assert demo_direct.seed_direct(conn, tenant_id=A, now=NOW, cfg=defaults()) == {}      # idempotent


def test_queue_channel_column_and_direct_tab(app_factory, seeded, pack):
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = c.get(f"{Q}/queue").text
        assert h.count('data-testid="queue-channel">Direct') == 2 and 'data-testid="queue-channel">ACDV' in h
        assert re.search(r'data-testid="direct-count">2<', h)
        d = c.get(f"{Q}/queue?view=direct").text
        assert pack["D1"] in d and pack["D2-ACDV"] not in d
        assert 'style="' not in h and 'style="' not in d


def test_case_header_contact_block_masked_and_audited_show(conn, app_factory, seeded, pack):
    ct = _contact(conn, pack["D1"])
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = c.get(f"{Q}/cases/{pack['D1']}").text
        assert 'data-testid="channel-tag">Direct' in h
        assert re.search(r'data-testid="intake-route">received by (mail scan|upload|email) \d+ [A-Z][a-z]{2}<', h)
        assert 'data-testid="our-reference">Our reference SYNDL' in h and "Control number" not in h
        assert ct["name"] in h and ct["city"] in h
        assert ct["street"] not in h and ct["phone"] not in h and "(•••) •••-" in h
        assert "placeholder 30 days" in h and "not verified" in h                                    # UX-63.3
        assert 'style="' not in h
        r = c.post(f"{Q}/cases/{pack['D1']}/actions/reveal_contact", data={"csrf": csrf_of(c)})
        assert r.status_code == 200 and ct["street"] in r.text and ct["phone"] in r.text
        again = c.get(f"{Q}/cases/{pack['D1']}").text
        assert ct["street"] not in again and "Consumer contact shown" in again                       # re-masked
    ev = conn.execute("SELECT actor_id, payload FROM audit_events WHERE tenant_id = %s AND case_id = %s AND "
                      "event_type = 'CASE_FIELD_REVEALED'", (A, pack["D1"])).fetchall()
    assert [(e["actor_id"], e["payload"]["field"]) for e in ev] == [("u-spec", "consumer_contact")]


def test_auditor_has_no_contact_show(app_factory, seeded, pack):
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-aud")
        h = c.get(f"{Q}/cases/{pack['D1']}").text
        assert 'data-testid="contact-block"' in h and 'data-testid="reveal-contact"' not in h
        assert c.post(f"{Q}/cases/{pack['D1']}/actions/reveal_contact", data={"csrf": csrf_of(c)}).status_code == 403


def test_link_banner_both_ways_and_compare(app_factory, seeded, pack):
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-sup1")
        h = c.get(f"{Q}/cases/{pack['D2']}").text
        assert 'data-testid="link-banner"' in h and pack["D2-ACDV"] in h and "within 90 days" in h
        assert pack["D2"] in c.get(f"{Q}/cases/{pack['D2-ACDV']}").text                             # UX-66.3a
        cmp = c.get(f"{Q}/cases/{pack['D2']}/compare/{pack['D2-ACDV']}")
        assert cmp.status_code == 200
        for row in ("cmp-disputed", "cmp-claims", "cmp-docs", "cmp-outcome", "cmp-new-info"):
            assert f'data-testid="{row}"' in cmp.text
        assert "None found" in cmp.text           # same letter through both channels: no new information
        assert 'style="' not in cmp.text
        assert c.get(f"{Q}/cases/{pack['D1']}/compare/{pack['D2-ACDV']}").status_code == 404


def test_portal_channel_column_filter_and_initials(conn, app_factory, seeded, pack):
    ct = _contact(conn, pack["D1"])
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-client-a")
        h = c.get("/client?period=all").text
        assert 'data-testid="client-channel">Direct' in h and 'data-testid="client-channel">ACDV' in h
        f = c.get("/client?period=all&channel=DIRECT").text
        assert pack["D1"] in f and pack["D2-ACDV"] not in f
        p = c.get(f"/client/cases/{pack['D1']}").text
        initials = " ".join(x[0] + "." for x in ct["name"].split())
        assert f"Consumer {initials}" in p and ct["name"] not in p and ct["street"] not in p and ct["phone"] not in p


def test_export_channel_links_and_client_copy_withholds_contact(conn, app_factory, seeded, pack):
    ct = _contact(conn, pack["D2"])
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        x = c.get(f"{Q}/cases/{pack['D2']}/export.json").json()
        assert x["channel_words"].startswith("Direct dispute (Reg V 1022.43), received by")
        assert "not verified" in x["channel_words"] and x["case"]["intake_route"]
        assert [l["case_id"] for l in x["linked_cases"]] == [pack["D2-ACDV"]]
        hx = c.get(f"{Q}/cases/{pack['D2']}/export.html").text
        assert 'data-testid="export-channel"' in hx and 'data-testid="export-links"' in hx
        a = c.get(f"{Q}/cases/{pack['D2-ACDV']}/export.json").json()
        assert a["channel_words"].startswith("Bureau request (ACDV)") and a["linked_cases"][0]["case_id"] == pack["D2"]
    conn.execute("ALTER TABLE cases DISABLE TRIGGER USER")      # the client export is for completed cases
    conn.execute("UPDATE cases SET state = 'SUBMITTED_STUB' WHERE case_id = %s", (pack["D2"],))
    conn.execute("ALTER TABLE cases ENABLE TRIGGER USER")
    conn.commit()
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-client-a")
        r = c.get(f"/client/cases/{pack['D2']}/export.json")
        assert r.status_code == 200, r.text
        body = r.text
        assert ct["street"] not in body and ct["phone"] not in body
        assert r.json()["dispute_as_received"]["consumer_contact"] == {
            "initials": " ".join(x[0] + "." for x in ct["name"].split())}


def test_correspondence_open_is_audited_once(conn, app_factory, seeded, pack, tmp_path):
    from synthgen import direct as sd
    b = sd.build_variant("follow_up_open", index=5)
    reply = b["envelopes"][1]
    reply["direct"]["account_number"] = repo.get_case(conn, tenant_id=A, case_id=pack["D1"])["account_number"]
    reply["direct"]["in_reply_to"] = repo.get_case(conn, tenant_id=A, case_id=pack["D1"])["control_number"]
    sor = tmp_path / "sor.jsonl"
    sor.write_text("")
    res = pipeline.process_dispute(conn, tenant_id=A, dispute=envelope_to_dispute(reply, tenant_id=A),
                                   deps=pipeline.default_deps(MockSystemOfRecord(sor), OfflineLlmClient(), defaults()),
                                   cfg=defaults(), now=NOW)
    conn.commit()
    assert res.state == "CORRESPONDENCE_ATTACHED" and res.case_id == pack["D1"]
    corr_id = dc.correspondence_for(conn, tenant_id=A, case_id=pack["D1"])[0]["corr_id"]
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = c.get(f"{Q}/cases/{pack['D1']}").text
        assert 'data-testid="corr-new">New' in h
        v = repo.get_case(conn, tenant_id=A, case_id=pack["D1"])["version"]
        r = c.post(f"{Q}/cases/{pack['D1']}/actions/open_correspondence",
                   data={"csrf": csrf_of(c), "corr_id": str(corr_id), "version": str(v)})
        assert r.status_code == 200 and "bank statement" in r.text and 'data-testid="corr-new"' not in r.text
    n = conn.execute("SELECT count(*) AS n FROM audit_events WHERE tenant_id = %s AND case_id = %s AND event_type = "
                     "'CORRESPONDENCE_OPENED'", (A, pack["D1"])).fetchone()["n"]
    assert n == 1
