"""PM ruling 2026-12-11 (b) on PR #59: with no disputed month identified, the ledger window and the payment profile
are NOT_APPLICABLE ("no disputed month identified"), not NOT_FOUND; MONTHS_UNDETERMINED keeps the case escalated, and
an evidence-critical required step at NOT_APPLICABLE never lets a case verify (rule N2). SYNTHETIC data only."""
from __future__ import annotations

from datetime import datetime, timezone

from test_agents_helpers import write_sor
from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.domain import (Category, Classification, EscalationReason, MonthComparison, MonthResult, Outcome,
                             Route)
from disputes.investigation import log as inv
from disputes.rules.outcome import NOT_APPLICABLE_RULE_ID, decide
from disputes.web import casedata as cd
from synthgen import generator
from test_rules_properties import _evidence

PH = frozenset({Category.PAYMENT_HISTORY})


def _near_verify():
    return dict(classification=Classification(PH, PH, PH, (), None, Route.INVESTIGATE, ()),
                comparisons=[MonthComparison("2026-03", 0, "PH_R0_CURRENT", "PH_R0_CURRENT", MonthResult.MATCH,
                                             ("EV-CYCLE-2026-03",))],
                evidence=_evidence(["2026-03"], [], 1, None), claims=[])


def test_a_required_step_not_applicable_never_lets_a_case_verify():
    case = _near_verify()
    assert decide(**case).outcome == Outcome.VERIFIED_AS_REPORTED
    for step in ("LEDGER_WINDOW", "PAYMENT_PROFILE", "FURNISHING_RECORD"):
        d = decide(**case, investigation_steps=((step, "NOT_APPLICABLE"),))
        assert d.outcome == Outcome.ESCALATED and d.escalation_reasons == (EscalationReason.EVIDENCE_MISSING,)
        assert [f.rule_id for f in d.firings if f.rule_id.startswith(NOT_APPLICABLE_RULE_ID)] == \
            [f"{NOT_APPLICABLE_RULE_ID}.{step}"]
    # routine steps at NOT_APPLICABLE (prior disputes) stay neutral
    assert decide(**case, investigation_steps=(("PRIOR_DISPUTES", "NOT_APPLICABLE"),)).outcome == \
        Outcome.VERIFIED_AS_REPORTED


def test_no_month_keeps_months_undetermined_and_adds_no_evidence_missing():
    case = {**_near_verify(), "comparisons": []}
    steps = (("LEDGER_WINDOW", "NOT_APPLICABLE"), ("PAYMENT_PROFILE", "NOT_APPLICABLE"))
    d = decide(**case, investigation_steps=steps)
    assert d.outcome == Outcome.ESCALATED and d.escalation_reasons == (EscalationReason.MONTHS_UNDETERMINED,)
    assert not [f for f in d.firings if f.rule_id.startswith(NOT_APPLICABLE_RULE_ID)]


def test_pipeline_logs_window_and_profile_not_applicable_when_no_month(conn, tenant, tmp_path):
    for idx in range(4):
        d = generator.build_case(20261211, idx, "ph_months_undetermined")
        env, acct, label = generator.finish(d, 20261211, set())
        assert label["gold"]["escalation_reasons"] == ["MONTHS_UNDETERMINED"]
        write_sor(tmp_path / "sor.jsonl", [acct], [env])
        deps = pipeline_deps(tmp_path)
        now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
        from disputes.workflow import pipeline
        res = pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env, tenant_id=tenant),
                                       deps=deps, cfg=defaults(), now=now)
        conn.commit()
        c = repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)
        assert c["state"] == "ESCALATED" and c["escalation_reasons"] == ["MONTHS_UNDETERMINED"], c["escalation_reasons"]
        steps = {s["step_type"]: s for s in inv.steps_for(conn, tenant_id=tenant, case_id=res.case_id)}
        for t in ("LEDGER_WINDOW", "PAYMENT_PROFILE"):
            assert steps[t]["result"] == "NOT_APPLICABLE" and steps[t]["detail"] == "no disputed month identified", t
        assert steps["FURNISHING_RECORD"]["result"] == "FOUND"
        # the reviewer still cannot verify: MONTHS_UNDETERMINED blocks the outcome
        b = cd.load_bundle(conn, tenant_id=tenant, case_id=res.case_id)
        assert cd.working_state(b)["outcome"] != "VERIFIED_AS_REPORTED"


def pipeline_deps(tmp_path):
    from disputes.workflow import pipeline
    return pipeline.default_deps(MockSystemOfRecord(tmp_path / "sor.jsonl"), OfflineLlmClient(), defaults())
