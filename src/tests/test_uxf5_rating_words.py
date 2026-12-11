"""UXF-5: payment ratings appear in plain words (shared label table) in the draft narrative and the rendered
response package; no rendered narrative or package carries a raw placeholder code (PH_...). The placeholder
note stays. ALL DATA SYNTHETIC (synthgen v0 cases through the real pipeline, offline stand-in)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import pytest

from test_agents_helpers import write_sor
from disputes.agents.draft import template_sentences
from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.domain import ArtifactKind, Correction, Decision, Outcome
from disputes.package import build, model as pm, render
from disputes.rating_labels import RATING_WORDS, rating_words
from disputes.web import casedata as cd
from disputes.web import views
from disputes.workflow import pipeline
from synthgen import generator

RAW = re.compile(r"\bPH_[A-Z0-9_]+")
NOW = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)


def test_one_label_table_for_views_corrections_and_drafts():
    assert views.rating_words is rating_words and views._PH_WORDS is RATING_WORDS
    from disputes.corrections import value_words
    assert value_words("payment_rating", "PH_R30") == "30 days late"
    assert rating_words("PH_UNKNOWN") == "PH_UNKNOWN"          # an unknown code is shown, never guessed


def test_correction_templates_use_words_for_ratings_and_other_fields():
    dec = Decision(Outcome.MODIFY, (), (Correction("2026-03", "payment_rating", "PH_R30", "PH_R0_CURRENT"),
                                        Correction("2026-03", "current_balance", "265982", "259482"),
                                        Correction("2026-03", "date_closed", None, "2026-02-14")), (), "2.0.0")
    _, after = template_sentences(dec, {"EV-CYCLE-2026-03"})
    texts = [s.text for s in after]
    assert "For March 2026, the payment rating changes from 30 days late to Current." in texts
    assert "For March 2026, the current balance changes from $2,659.82 to $2,594.82." in texts
    assert "For March 2026, the date closed changes from blank to 14 Feb 2026." in texts
    assert not any(RAW.search(t) for t in texts)


@pytest.mark.parametrize("scenario,idx", [("ph_modify", 0), ("ph_modify", 1), ("ph_verify", 2), ("ph_claim_month_extends", 3)])
def test_rendered_narrative_and_package_carry_no_raw_rating_code(conn, tenant, tmp_path, scenario, idx):
    d = generator.build_case(777, idx, scenario)
    env, acct, label = generator.finish(d, 777, set())
    write_sor(tmp_path / "sor.jsonl", [acct], [env])
    deps = pipeline.default_deps(MockSystemOfRecord(tmp_path / "sor.jsonl"), OfflineLlmClient(), defaults())
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env, tenant_id=tenant),
                                   deps=deps, cfg=defaults(), now=now)
    conn.commit()
    draft = repo.latest_artifact(conn, tenant_id=tenant, case_id=res.case_id, kind=ArtifactKind.DRAFT)
    assert draft is not None
    sentences = [s["text"] for s in draft["data"]["sentences"]]
    assert sentences and not [t for t in sentences if RAW.search(t)], sentences
    b = cd.load_bundle(conn, tenant_id=tenant, case_id=res.case_id)
    w = cd.working_state(b)
    pkg = build.build_package(b, w, approvals=[], authorised_name="Test Reviewer (SYNTHETIC)",
                              versions={"rules_version": "2.0.0"}, now=NOW)
    if scenario == "ph_modify":
        assert w["outcome"] == "MODIFY"
        assert any(RAW.search(str(m.get("reported"))) for m in pkg["month_by_month"])   # stored package keeps codes
        assert any("changes from" in t and "days late" in t for t in sentences)
    html = render.render_package_html(pm.package_document({"data": pkg}, []), masked=True)
    assert not RAW.search(html), RAW.findall(html)[:5]
    assert "placeholder codes" in html                       # the placeholder note stays


def test_reported_late_claim_is_contradicted_only_when_the_month_was_reported_current():
    """UXF-5 / R-50 CLEAN example: "my report shows a late mark" against a month reported Current and not
    past due is CONTRADICTED (so K1 can verify); a month reported late falls through to NOT_ADDRESSABLE."""
    from disputes.agents import offline
    claim = {"claim_id": "C1", "quote": "My credit report shows a 30-day late mark for May 2026.",
             "claim_type": "PAYMENT_EVENT", "months": ["2026-05"]}

    def run(rating, dpd):
        ev = [{"evidence_id": "EV-CYCLE-2026-05", "kind": "cycle",
               "content": {"cycle_month": "2026-05", "reported_rating": rating, "dpd_at_cycle": dpd}}]
        return offline.map_claims({"claims": [claim], "evidence": ev})["mappings"][0]

    ok = run("PH_R0_CURRENT", 0)
    assert ok["finding"] == "CONTRADICTED" and ok["evidence_ids"] == ["EV-CYCLE-2026-05"]
    assert run("PH_R30", 35)["finding"] == "NOT_ADDRESSABLE"
    assert run("PH_R0_CURRENT", 40)["finding"] == "NOT_ADDRESSABLE"   # reported Current but past due: not settled here
