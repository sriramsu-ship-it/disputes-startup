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
    envs, accts, furn = build_demo_fixture()
    for name, rows in (("envelopes.jsonl", envs), ("sor_accounts.jsonl", accts), ("sor_furnishing.jsonl", furn)):
        committed = [json.loads(l) for l in (demo_direct.FIXTURE_DIR / name).read_text().splitlines() if l.strip()]
        assert committed == json.loads(json.dumps(rows)), name
    assert all(e["synthetic"] for e in envs) and all(a["account_number"].startswith("SYNACCT8") for a in accts)
    # UX review PR #56 must-fix 4: every demo account has a furnishing record, with the ACDV's bureau in it (AC-55.2)
    furnished = {f["account_number"]: set(f["furnished_to"]) for f in furn}
    assert set(furnished) == {a["account_number"] for a in accts}
    for e in envs:
        if "acdv" in e:
            assert e["acdv"]["cra"] in furnished[e["acdv"]["account_number"]]


def test_d2_pair_reads_the_furnishing_record(conn, pack):
    """Regression, UX review PR #56 must-fix 4: step "Bureaus this account is reported to" said "no furnishing record"
    on the D2 pair although SYNTH-CRA-1 had sent an ACDV on the account. Root cause: direct_v1 had no
    sor_furnishing.jsonl. A direct dispute (no requesting bureau) must read FOUND, not MISMATCH."""
    for gid in ("D1", "D2-ACDV", "D2"):
        steps = conn.execute("SELECT result, detail FROM investigation_steps WHERE tenant_id = %s AND case_id = %s "
                             "AND step_type = 'FURNISHING_RECORD'", (A, pack[gid])).fetchall()
        assert [s["result"] for s in steps] == ["FOUND"], (gid, steps)
        assert "SYNTH-CRA-1" in steps[0]["detail"]
        if gid != "D2-ACDV":
            assert "no requesting bureau" in steps[0]["detail"]


def test_direct_case_approval_blocked_until_results_letter(conn, seeded, pack):
    """PM ruling 2026-12-11 (6): approval of a DIRECT case is blocked through approval_blockers."""
    from disputes.web import actions as act
    from disputes.web import casedata as cd
    from disputes.domain import Role
    from disputes.contracts_bridge import StubResponseSink
    actor = act.Actor("u-spec", Role.SPECIALIST, "Sam Okafor (SYNTHETIC)")
    cid = pack["D1"]
    act.open_case(conn, tenant_id=A, case_id=cid, actor=actor)
    conn.commit()
    b = cd.load_bundle(conn, tenant_id=A, case_id=cid)
    assert cd.DIRECT_BLOCKER in cd.approval_blockers(b, narrative_max_words=200)
    assert cd.approval_blockers(b, narrative_max_words=200)[0].startswith("Results letter not built yet")
    with pytest.raises(act.ActionError, match="Results letter not built yet"):
        act.approve(conn, tenant_id=A, case_id=cid, actor=actor, sink=StubResponseSink())
    conn.rollback()
    assert repo.get_case(conn, tenant_id=A, case_id=cid)["state"] == "IN_REVIEW"
    acdv = cd.load_bundle(conn, tenant_id=A, case_id=pack["D2-ACDV"])
    assert cd.DIRECT_BLOCKER not in cd.approval_blockers(acdv, narrative_max_words=200)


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
        # UX review PR #56 must-fix 3 / PM ruling 5: linked chip on BOTH rows; Repeat only where R-04 applies
        row = lambda cid: h[h.index(f'data-case-id="{cid}"'):].split("</tr>")[0]
        assert "Linked · also by ACDV" in row(pack["D2"]) and "Repeat" in row(pack["D2"])
        assert "Linked · also by direct letter" in row(pack["D2-ACDV"]) and "Repeat" not in row(pack["D2-ACDV"])
        assert "Linked ·" not in row(pack["D1"])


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
        assert '>Show contact details</button>' in h and '>Show account number</button>' in h       # UX M1
        assert re.search(r'data-testid="contact-phone">[^<]*</span>\s*<form[^>]*reveal_contact', h)   # inline
        # a <form> closes an open <p>, which pushed the links onto their own lines: no reveal form inside a <p>
        head = h[h.index('class="case-head"'):h.index('class="ruler')]
        assert "<p" not in re.sub(r"<p class=\"(crumb|demo-note)\"", "", head)
        assert "(placeholder: 30 days counting the received date as day 1, not verified)" in h and "not verified" in h                                    # UX-63.3
        assert 'style="' not in h
        r = c.post(f"{Q}/cases/{pack['D1']}/actions/reveal_contact", data={"csrf": csrf_of(c)})
        assert r.status_code == 200 and ct["street"] in r.text and ct["phone"] in r.text
        again = c.get(f"{Q}/cases/{pack['D1']}").text
        assert ct["street"] not in again and "Consumer contact shown" in again                       # re-masked
    ev = conn.execute("SELECT actor_id, payload FROM audit_events WHERE tenant_id = %s AND case_id = %s AND "
                      "event_type = 'CASE_FIELD_REVEALED'", (A, pack["D1"])).fetchall()
    assert [(e["actor_id"], e["payload"]["field"]) for e in ev] == [("u-spec", "consumer_contact")]


def test_auditor_has_audited_contact_show_admin_has_none(conn, app_factory, seeded, pack):
    """PM ruling 2026-12-11 (4): AUDITOR masked with the audited Show; ADMIN masked, no Show."""
    ct = _contact(conn, pack["D1"])
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-aud")
        h = c.get(f"{Q}/cases/{pack['D1']}").text
        assert 'data-testid="contact-block"' in h and 'data-testid="reveal-contact"' in h and ct["phone"] not in h
        r = c.post(f"{Q}/cases/{pack['D1']}/actions/reveal_contact", data={"csrf": csrf_of(c)})
        assert r.status_code == 200 and ct["phone"] in r.text
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-admin")
        h = c.get(f"{Q}/cases/{pack['D1']}").text
        assert 'data-testid="contact-block"' in h and 'data-testid="reveal-contact"' not in h and ct["phone"] not in h
        assert c.post(f"{Q}/cases/{pack['D1']}/actions/reveal_contact", data={"csrf": csrf_of(c)}).status_code == 403
    ev = conn.execute("SELECT actor_id, actor_role FROM audit_events WHERE tenant_id = %s AND case_id = %s AND "
                      "event_type = 'CASE_FIELD_REVEALED'", (A, pack["D1"])).fetchall()
    assert [(e["actor_id"], e["actor_role"]) for e in ev] == [("u-aud", "AUDITOR")]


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
        assert "None found: same disputed item, same claim text, same document (identical content)." in cmp.text
        assert 'colspan="2" class="new-info"' in cmp.text and "Identical content (same file hash)." in cmp.text
        assert "It doesn't change either case." in cmp.text and "Open · proposed:" in cmp.text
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
    assert res.case_id != pack["D1"]                                 # PM ruling 2026-12-11 (3): its own case
    assert dc.correspondence_for(conn, tenant_id=A, case_id=pack["D1"]) == []
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-aud")
        h = c.get(f"{Q}/cases/{res.case_id}").text
        assert "Proposed:" in h and 'data-testid="confirm-attach"' not in h
        assert c.post(f"{Q}/cases/{res.case_id}/actions/confirm_attach",
                      data={"csrf": csrf_of(c)}).status_code == 403
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = c.get(f"{Q}/cases/{res.case_id}").text
        assert 'data-testid="confirm-attach"' in h and 'data-testid="attach-status"' in h
        r = c.post(f"{Q}/cases/{res.case_id}/actions/confirm_attach", data={"csrf": csrf_of(c)})
        assert r.status_code == 200 and f"Closed as attached to {pack['D1']} by Sam Okafor, " in r.text   # UX PR #59 M2
        assert 'data-testid="attached-closed"' in r.text and 'data-testid="confirm-attach"' not in r.text
        assert "ruler-ends" not in r.text and "Closed as attached to " + pack["D1"] in r.text        # no SLA of its own
        assert repo.get_case(conn, tenant_id=A, case_id=res.case_id)["state"] == "ATTACHED"
        assert f"{res.case_id} is closed as attached" in c.get(f"{Q}/cases/{pack['D1']}").text
        corr_id = dc.correspondence_for(conn, tenant_id=A, case_id=pack["D1"])[0]["corr_id"]
        h = c.get(f"{Q}/cases/{pack['D1']}").text
        assert 'data-testid="corr-new">New' in h
        v = repo.get_case(conn, tenant_id=A, case_id=pack["D1"])["version"]
        r = c.post(f"{Q}/cases/{pack['D1']}/actions/open_correspondence",
                   data={"csrf": csrf_of(c), "corr_id": str(corr_id), "version": str(v)})
        assert r.status_code == 200 and "bank statement" in r.text and 'data-testid="corr-new"' not in r.text
    n = conn.execute("SELECT count(*) AS n FROM audit_events WHERE tenant_id = %s AND case_id = %s AND event_type = "
                     "'CORRESPONDENCE_OPENED'", (A, pack["D1"])).fetchone()["n"]
    assert n == 1


def _nothing_found_case(conn, tmp_path):
    """A DIRECT case whose account has no R-55 furnishing record: escalated under R-54.NOTHING_FOUND (rules 2.1.0)."""
    from synthgen import direct as sd
    b = sd.build_variant("standard", index=7)
    sor = tmp_path / "sor.jsonl"
    sor.write_text("".join(json.dumps(a) + "\n" for a in b["accounts"]))
    res = pipeline.process_dispute(conn, tenant_id=A, dispute=envelope_to_dispute(b["envelopes"][0], tenant_id=A),
                                   deps=pipeline.default_deps(MockSystemOfRecord(sor), OfflineLlmClient(), defaults()),
                                   cfg=defaults(), now=NOW)
    conn.commit()
    return res


def test_r54_nothing_found_reason_in_the_decision_panel(conn, app_factory, seeded, tmp_path):
    """PM ruling 2026-12-11: the proposal is ESCALATED and the panel names the step in plain words."""
    res = _nothing_found_case(conn, tmp_path)
    assert res.state == "ESCALATED"
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = c.get(f"{Q}/cases/{res.case_id}").text
        assert ("Triggered by: no record found for a required check (bureaus this account is reported to). "
                "Someone must find it before the case can be verified.") in h
        assert "R-54.NOTHING_FOUND.FURNISHING_RECORD" in h and "A record we need is missing" in h


def test_ux_followups_f2_f3_f5(conn, app_factory, seeded, pack):
    """UX re-check of PR #56 (2026-12-11) F2 portal headers, F3 blocked caption, F5 queue chip words."""
    from disputes.web import actions as act
    from disputes.domain import Role
    act.open_case(conn, tenant_id=A, case_id=pack["D1"], actor=act.Actor("u-spec", Role.SPECIALIST, "Sam (SYNTHETIC)"))
    repo.update_case_fields(conn, tenant_id=A, case_id=pack["D2"], escalation_reasons=["DOC_UNREADABLE",
                                                                                       "MONTHS_UNDETERMINED"])
    conn.commit()
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-client-a")
        h = c.get("/client?period=all").text
        assert '<th scope="col" class="num">Due date</th>' in h and '<th scope="col" class="num">Our target</th>' in h
        assert "Bureau due date</th>" not in h
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = c.get(f"{Q}/cases/{pack['D1']}").text
        assert 'data-testid="blocked-results-letter">Blocked until the results letter is built.' in h
        q = c.get(f"{Q}/queue?state=ALL").text
        assert ">Document can&#39;t be read<" in q and ">Disputed months unclear<" in q
        assert ">DOC_UNREADABLE<" not in q and ">MONTHS_UNDETERMINED<" not in q


def test_ux_followups_f4_f6_attach_button_and_compare_span(conn, app_factory, seeded, pack, tmp_path):
    from synthgen import direct as sd
    b = sd.build_variant("follow_up_open", index=5)
    reply = b["envelopes"][1]
    d1 = repo.get_case(conn, tenant_id=A, case_id=pack["D1"])
    reply["direct"]["account_number"], reply["direct"]["in_reply_to"] = d1["account_number"], d1["control_number"]
    sor = tmp_path / "sor.jsonl"
    sor.write_text("")
    res = pipeline.process_dispute(conn, tenant_id=A, dispute=envelope_to_dispute(reply, tenant_id=A),
                                   deps=pipeline.default_deps(MockSystemOfRecord(sor), OfflineLlmClient(), defaults()),
                                   cfg=defaults(), now=NOW)
    conn.commit()
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        h = c.get(f"{Q}/cases/{res.case_id}").text
        assert f'<button class="btn" type="submit" data-testid="confirm-attach">Attach to {pack["D1"]}</button>' in h
        assert (f"Attaching adds this letter to {pack['D1']} as correspondence and closes this case as attached. "
                "Not attaching keeps it as its own case.") in h
        cmp = c.get(f"{Q}/cases/{pack['D2']}/compare/{pack['D2-ACDV']}").text
        assert re.search(r'data-testid="cmp-docs-same"><th scope="row">Same documents\?</th><td colspan="2">', cmp)
    from disputes.web import app as webapp
    css = __import__("pathlib").Path(webapp.__file__).parent / "static" / "app.css"
    assert '.compare-table td[colspan="2"]' in css.read_text()


def test_ux_pr59_attached_case_leaves_open_views_and_asks_for_no_work(conn, app_factory, seeded, pack):
    """UX review PR #59 must-fixes: (1) an ATTACHED case is in no open view or count and shows no clock, dates or
    reasons of its own; (2) its page asks for no work, has one banner with the person's display name; (3) the case it
    joined lists the letter as correspondence "attached from" it and the queue flags new correspondence; small item 4:
    the portal points at the joined case."""
    from synthgen import direct as sd
    b = sd.build_variant("follow_up_open", index=5)
    reply = b["envelopes"][1]
    d1 = repo.get_case(conn, tenant_id=A, case_id=pack["D1"])
    reply["direct"]["account_number"], reply["direct"]["in_reply_to"] = d1["account_number"], d1["control_number"]
    res = pipeline.process_dispute(conn, tenant_id=A, dispute=envelope_to_dispute(reply, tenant_id=A),
                                   deps=pipeline.default_deps(MockSystemOfRecord(demo_direct.FIXTURE_DIR / "sor_accounts.jsonl"),
                                                              OfflineLlmClient(), defaults()), cfg=defaults(), now=NOW)
    conn.commit()
    att = res.case_id
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-spec")
        before = c.get(f"{Q}/queue?view=direct").text
        n_before = int(re.search(r'data-testid="direct-count">(\d+)<', before).group(1))
        h = c.get(f"{Q}/cases/{att}").text
        assert 'data-testid="inv-callout"' in h                                # it asked for work while open
        r = c.post(f"{Q}/cases/{att}/actions/confirm_attach", data={"csrf": csrf_of(c)})
        assert r.status_code == 200
        h = r.text
        # (2) one banner, display name, no approval prompt or required counts, steps collapsed
        assert f"Closed as attached to {pack['D1']} by Sam Okafor, 11 Dec. The dispute is handled there." in h
        assert "u-spec," not in h and "Attached as correspondence. This case is closed as attached." not in h
        assert 'alert-ok' not in h
        for t in ("inv-callout", "inv-tally", "decision-tally", "blockers", "approve-btn"):
            assert f'data-testid="{t}"' not in h, t
        assert "Approval needs" not in h and "Steps recorded before it was attached" in h
        # (1) not in any open view or count; in "Everything" it shows no clock, dates, reasons or proposal
        for url in (f"{Q}/queue", f"{Q}/queue?view=direct", f"{Q}/queue?state=ESCALATED",
                    f"{Q}/queue?flag=DOC_UNREADABLE"):
            assert f'data-case-id="{att}"' not in c.get(url).text, url
        after = c.get(f"{Q}/queue?view=direct").text
        assert int(re.search(r'data-testid="direct-count">(\d+)<', after).group(1)) == n_before - 1
        everything = c.get(f"{Q}/queue?state=ALL").text
        row = everything[everything.index(f'data-case-id="{att}"'):]
        row = row[:row.index("</tr>")]
        assert ">Attached<" in row and f"Attached to {pack['D1']}" in row and 'data-testid="queue-attached"' in row
        assert "clock-" not in row.split(">", 1)[1] and "queue-reason" not in row
        assert str(repo.get_case(conn, tenant_id=A, case_id=att)["response_due_date"]) not in row
        # (3) the joined case lists the letter, says where it came from, and the queue flags it until opened
        j = c.get(f"{Q}/cases/{pack['D1']}").text
        assert re.search(r"Letter and 1 document, 9 Dec by upload \(attached from <a href=\"[^\"]+\">" + att + "</a>\)", j)
        assert 'data-testid="corr-new">New' in j
        q = c.get(f"{Q}/queue").text
        d1row = q[q.index(f'data-case-id="{pack["D1"]}"'):]
        assert 'data-testid="new-corr-chip">New correspondence to review<' in d1row[:d1row.index("</tr>")]
        corr_id = dc.correspondence_for(conn, tenant_id=A, case_id=pack["D1"])[0]["corr_id"]
        v = repo.get_case(conn, tenant_id=A, case_id=pack["D1"])["version"]
        o = c.post(f"{Q}/cases/{pack['D1']}/actions/open_correspondence",
                   data={"csrf": csrf_of(c), "corr_id": str(corr_id), "version": str(v)}).text
        assert "opened by Sam Okafor, " in o and "opened by u-spec" not in o
        assert 'data-testid="new-corr-chip"' not in c.get(f"{Q}/queue").text
    with TestClient(app_factory()) as c:
        login(c, seeded, "u-client-a")
        p = c.get(f"/client/cases/{att}").text
        assert f'Outcome: see <a href="/client/cases/{pack["D1"]}">{pack["D1"]}</a>' in p and "Outcome pending" not in p
