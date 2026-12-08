"""G-b2 referenced-enclosure check (docs/engineering/proposed-guards-b2-b4.md): a letter that says it encloses or
attaches a document, on an ACDV with no attachment beyond that letter, can never be VERIFIED; decide() escalates
CLAIM_UNRESOLVED under rule G-b2 ("consumer refers to a document we did not receive"). Only adds an escalation.
ALL DATA SYNTHETIC."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from hypothesis import given, settings
from hypothesis import strategies as st

from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.domain import EscalationReason, Outcome
from disputes.rules.evidence import GB2_RULE_ID, GB2_TEXT, enclosure_references, make_evidence
from disputes.rules.outcome import decide
from disputes.workflow import pipeline
from synthgen import generator
from test_rules_properties import NOW, SETTINGS, check_invariants, near_verify_case

CU = EscalationReason.CLAIM_UNRESOLVED


def refs(text: str) -> list[dict]:
    return enclosure_references([("A1", text)])


# ------------------------------------------------------------------ detection (pure)
def test_detects_the_enclosure_wordings_named_in_the_guard_proposal():
    for s in ("Enclosed is my bank statement showing the payment cleared.",
              "I have attached a bank statement proving the March 2026 payment cleared on time.",
              "I am including my bank statement for 04/2026.",
              "My bank statement, enclosed, shows the payment going through on time.",
              "Copies of my receipts are attached.",
              "Please find enclosed my bank statement.",
              "I am sending you a copy of the cancelled check."):
        assert refs(s), s


def test_negatives_do_not_fire():
    for s in ("I have attached nothing.",
              "I am attaching what I have, but please check your own records.",   # generator filler on clean cases
              "I did not attach my bank statement because I could not find it.",
              "I will attach my statement once I find it.",
              "If you need proof I can send copies of my bank statements.",
              "Attached is my dispute letter.",                                      # the letter IS the attachment
              "This letter is attached to my online dispute.",
              "I have enclosed a copy of this letter for your records.",
              "My balance included a late fee I never agreed to.",
              "All my payments, including my March payment, were on time.",
              "I have kept every receipt.",
              "Please check your records."):
        assert refs(s) == [], s


def test_one_reference_per_sentence_with_attachment_id_and_short_excerpt():
    r = enclosure_references([("A7", "Dear Sir,\nEnclosed is my bank statement. I have attached a receipt too.\n")])
    assert [x["attachment_id"] for x in r] == ["A7", "A7"]
    assert all(len(x["excerpt"]) <= 80 for x in r) and r[0]["excerpt"].lower().startswith("enclosed is my bank statement")


# ------------------------------------------------------------------ decide()
def _verify_case(letter: str | None, extra_attachment: bool = False) -> dict:
    """A clean VERIFY input (one month MATCH, claim CONTRADICTED) plus the letter as attachment A1."""
    from disputes.domain import Category, Claim, ClaimFinding, Classification, MonthComparison, MonthResult, Route
    m = "2026-03"
    ev = [make_evidence("EV-ACDV", "acdv", "acdv", NOW, {"x": 1}),
          make_evidence("EV-ACCOUNT", "account", "mock_sor", NOW, {"a": 1}),
          make_evidence(f"EV-CYCLE-{m}", "cycle", "mock_sor", NOW, {"cycle_month": m})]
    if letter is not None:
        ev.append(make_evidence("EV-ATT-A1", "attachment", "acdv", NOW, {"attachment_id": "A1", "extracted_text": letter}))
    if extra_attachment:
        ev.append(make_evidence("EV-ATT-A2", "attachment", "acdv", NOW,
                                {"attachment_id": "A2", "extracted_text": "SYNTHETIC BANK STATEMENT"}))
    cats = frozenset({Category.PAYMENT_HISTORY})
    return dict(classification=Classification(cats, cats, cats, (), None, Route.INVESTIGATE, ()),
                comparisons=[MonthComparison(m, 0, "PH_R0_CURRENT", "PH_R0_CURRENT", MonthResult.MATCH, (f"EV-CYCLE-{m}",))],
                evidence=ev,
                claims=[Claim("C1", "t", "q", "A1", None, "PAYMENT_EVENT", (m,), ClaimFinding.CONTRADICTED, (f"EV-CYCLE-{m}",))])


def test_letter_only_enclosure_blocks_verify_with_rule_g_b2_and_plain_reason():
    d = decide(**_verify_case("I was never late in March 2026. Enclosed is my bank statement."))
    assert d.outcome == Outcome.ESCALATED and d.escalation_reasons == (CU,)
    f = next(f for f in d.firings if f.rule_id == GB2_RULE_ID)
    assert f.result == "CLAIM_UNRESOLVED" and f.evidence_ids == ("EV-ATT-A1",)
    assert f.detail.startswith(GB2_TEXT) and "Enclosed is my bank statement" in f.detail
    assert GB2_TEXT == "consumer refers to a document we did not receive"


def test_controls_still_verify():
    assert decide(**_verify_case("I was never late in March 2026.")).outcome == Outcome.VERIFIED_AS_REPORTED
    assert decide(**_verify_case("I have attached nothing.")).outcome == Outcome.VERIFIED_AS_REPORTED
    assert decide(**_verify_case("Attached is my dispute letter.")).outcome == Outcome.VERIFIED_AS_REPORTED
    # the document arrived: the ACDV carries an attachment beyond the letter
    d = decide(**_verify_case("Enclosed is my bank statement.", extra_attachment=True))
    assert d.outcome == Outcome.VERIFIED_AS_REPORTED and not any(f.rule_id == GB2_RULE_ID for f in d.firings)
    assert decide(**_verify_case(None)).outcome == Outcome.VERIFIED_AS_REPORTED


def test_already_escalated_case_gets_a_note_not_a_second_reason():
    c = _verify_case("Enclosed is my bank statement.")
    c["upstream_escalations"] = (EscalationReason.BREACHED,)
    d = decide(**c)
    assert d.escalation_reasons == (EscalationReason.BREACHED,)
    assert any(f.rule_id == GB2_RULE_ID and f.result == "NOTE" for f in d.firings)


# ------------------------------------------------------------------ property (T0): >= 10,000 generated inputs
_LEADS = ["", "Also, ", "To show this, ", "For your review, ", "As proof, "]
_DOCS = ["bank statement", "statement", "receipt", "receipts", "cancelled check", "payment confirmation",
         "screenshot of the payment", "copy of my bank statement", "copies of my statements", "proof of payment",
         "paid-in-full letter", "letter from my bank", "credit card statement", "documents", "paperwork"]
_A = ["Enclosed is my {doc}", "Enclosed please find my {doc}", "I have attached my {doc}", "I've attached a {doc}",
      "I am attaching the {doc}", "Attached is my {doc}", "Please find attached my {doc}", "I am including my {doc}",
      "I enclosed the {doc}", "I am sending you my {doc}", "See the attached {doc}", "Please see the enclosed {doc}"]
_B = ["My {doc} is enclosed", "The {doc} is attached", "The {doc} I have included shows the payment",
      "My {doc}, enclosed, shows the payment cleared"]
_FILLER = ["I was never late.", "Please check your own records.", "I have kept every receipt.",
           "I am attaching what I have, but please check your own records.", "Thank you.", "Sincerely,",
           "Please correct this.", "This has been very stressful.", "Dear Sir or Madam,"]


@st.composite
def enclosure_letter(draw):
    tmpl = draw(st.sampled_from(_A + _B))
    sent = draw(st.sampled_from(_LEADS)) + tmpl.format(doc=draw(st.sampled_from(_DOCS)))
    sent = sent[0].upper() + sent[1:] + draw(st.sampled_from([".", " for March 2026.", ", which shows I paid on time."]))
    before = draw(st.lists(st.sampled_from(_FILLER), max_size=4))
    after = draw(st.lists(st.sampled_from(_FILLER), max_size=4))
    return "\n".join(before + [sent] + after)


@settings(max_examples=10_000, **SETTINGS)
@given(case=near_verify_case(), letter=enclosure_letter())
def test_property_enclosure_letter_without_attachment_never_verifies(case, letter):
    assert enclosure_references([("A1", letter)]), letter     # the generated letter does reference a document
    base = decide(**case)
    ev = [e for e in case["evidence"] if e.kind != "attachment"]
    with_letter = dict(case, evidence=ev + [make_evidence("EV-ATT-A1", "attachment", "acdv", NOW,
                                                          {"attachment_id": "A1", "extracted_text": letter})])
    out = check_invariants(with_letter)                        # every B1 invariant still holds
    d = decide(**with_letter)
    assert out != Outcome.VERIFIED_AS_REPORTED
    assert set(base.escalation_reasons) <= set(d.escalation_reasons)    # only adds an escalation
    if base.outcome == Outcome.VERIFIED_AS_REPORTED:
        assert d.outcome == Outcome.ESCALATED and d.escalation_reasons == (CU,)
        assert any(f.rule_id == GB2_RULE_ID and f.result == CU.value for f in d.firings)
    else:
        assert d.outcome == base.outcome and set(d.escalation_reasons) == set(base.escalation_reasons)


# ------------------------------------------------------------------ end to end (real pipeline, offline reader)
def _run(conn, tenant, tmp_path, sentence: str, *, with_statement: bool = False, seed: int = 20261208, idx: int = 3):
    d = generator.build_case(seed, idx, "ph_verify")
    m = d.acdv["disputed_months"][0]
    d.letter_sentences = d.letter_sentences[:-2] + [(sentence, None)] + d.letter_sentences[-2:]
    if with_statement:
        d.extra_attachments.append(generator._bank_statement(d, m))
    d.expected = None
    env, acct, _ = generator.finish(d, seed, set())
    (tmp_path / "sor.jsonl").write_text(json.dumps(acct) + "\n")
    deps = pipeline.default_deps(MockSystemOfRecord(tmp_path / "sor.jsonl"), OfflineLlmClient(), defaults())
    now = datetime.fromisoformat(env["fixture_meta"]["ingest_date"]).replace(hour=12, tzinfo=timezone.utc)
    res = pipeline.process_dispute(conn, tenant_id=tenant, dispute=acdv_to_dispute(env, tenant_id=tenant),
                                   deps=deps, cfg=defaults(), now=now)
    conn.commit()
    case = repo.get_case(conn, tenant_id=tenant, case_id=res.case_id)
    ev = [e for e in repo.audit_events_for_case(conn, tenant_id=tenant, case_id=res.case_id)
          if e["event_type"] == "RULE_EVALUATED"]
    return case, ev[-1]["payload"]


def test_e2e_enclosure_without_document_escalates_and_audits_g_b2(conn, tenant, tmp_path):
    case, p = _run(conn, tenant, tmp_path, "I have attached my bank statement for that month.")
    assert case["state"] == "ESCALATED" and "CLAIM_UNRESOLVED" in case["escalation_reasons"]
    f = next(f for f in p["firings"] if f["rule_id"] == GB2_RULE_ID)
    assert f["result"] == "CLAIM_UNRESOLVED" and f["detail"].startswith(GB2_TEXT)


def test_e2e_control_without_enclosure_verifies(conn, tenant, tmp_path):
    case, p = _run(conn, tenant, tmp_path, "Please check the month again.")
    assert case["proposed_outcome"] == "VERIFIED_AS_REPORTED"


def test_e2e_attached_nothing_verifies(conn, tenant, tmp_path):
    case, p = _run(conn, tenant, tmp_path, "I have attached nothing.")
    assert case["proposed_outcome"] == "VERIFIED_AS_REPORTED" and not any(f["rule_id"] == GB2_RULE_ID for f in p["firings"])


def test_e2e_document_received_does_not_fire_g_b2(conn, tenant, tmp_path):
    case, p = _run(conn, tenant, tmp_path, "I have attached my bank statement for that month.", with_statement=True)
    assert not any(f["rule_id"] == GB2_RULE_ID and f["result"] == "CLAIM_UNRESOLVED" for f in p["firings"])
