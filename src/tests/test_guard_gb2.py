"""G-b2 referenced-enclosure check (docs/engineering/proposed-guards-b2-b4.md; PM ruling 2026-12-08, product
policy): a consumer-authored letter that says it encloses or attaches a document, on an ACDV with no non-letter
attachment, can never be VERIFIED; decide() escalates CLAIM_UNRESOLVED under rule G-b2 ("consumer refers to a
document we did not receive"). G-b2.NO_CLAIMS: any consumer-authored letter with zero claims can never be VERIFIED.
Both only add an escalation. ALL DATA SYNTHETIC."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from hypothesis import given, settings
from hypothesis import strategies as st

from test_agents_helpers import write_sor
from disputes.agents.llm import OfflineLlmClient
from disputes.config import defaults
from disputes.contracts_bridge import MockSystemOfRecord, acdv_to_dispute
from disputes.db import repo
from disputes.domain import EscalationReason, Outcome
from disputes.rules.evidence import (GB2_NO_CLAIMS_RULE_ID, GB2_NO_CLAIMS_TEXT, GB2_RULE_ID, GB2_TEXT,
                                     enclosure_references, is_consumer_letter, make_evidence)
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
STATEMENT = "SYNTHETIC BANK STATEMENT\nAccount holder: Test Person\nStatement period: 2026-03-01 to 2026-03-28"


def _verify_case(letter: str | None, extra_attachment: bool = False, extra_texts: tuple = (),
                 claim_sources: tuple = ("A1",)) -> dict:
    """A clean VERIFY input (one month MATCH, each claim CONTRADICTED) plus the letter as attachment A1;
    `extra_attachment` adds a bank statement (a non-letter) as A2; `extra_texts` add further attachments A3..."""
    from disputes.domain import Category, Claim, ClaimFinding, Classification, MonthComparison, MonthResult, Route
    m = "2026-03"
    ev = [make_evidence("EV-ACDV", "acdv", "acdv", NOW, {"x": 1}),
          make_evidence("EV-ACCOUNT", "account", "mock_sor", NOW, {"a": 1}),
          make_evidence(f"EV-CYCLE-{m}", "cycle", "mock_sor", NOW, {"cycle_month": m})]
    if letter is not None:
        ev.append(make_evidence("EV-ATT-A1", "attachment", "acdv", NOW, {"attachment_id": "A1", "extracted_text": letter}))
    if extra_attachment:
        ev.append(make_evidence("EV-ATT-A2", "attachment", "acdv", NOW,
                                {"attachment_id": "A2", "extracted_text": STATEMENT}))
    for i, t in enumerate(extra_texts, start=3):
        ev.append(make_evidence(f"EV-ATT-A{i}", "attachment", "acdv", NOW, {"attachment_id": f"A{i}", "extracted_text": t}))
    cats = frozenset({Category.PAYMENT_HISTORY})
    return dict(classification=Classification(cats, cats, cats, (), None, Route.INVESTIGATE, ()),
                comparisons=[MonthComparison(m, 0, "PH_R0_CURRENT", "PH_R0_CURRENT", MonthResult.MATCH, (f"EV-CYCLE-{m}",))],
                evidence=ev,
                claims=[Claim(f"C{i}", "t", "q", src, None, "PAYMENT_EVENT", (m,), ClaimFinding.CONTRADICTED,
                              (f"EV-CYCLE-{m}",)) for i, src in enumerate(claim_sources, 1)])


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


# ------------------------------------------------------------------ PM ruling 2026-12-08: any consumer letter
def test_letter_classifier():
    assert is_consumer_letter("I was never late in March 2026.")
    assert is_consumer_letter("Please fix my account.")
    assert is_consumer_letter("See the attached bank statement.")      # a cover note: refers to an enclosure
    assert not is_consumer_letter(STATEMENT)                            # a bank statement is not a letter
    assert not is_consumer_letter("Portland, ME 04101  Statement period 2026-03")
    assert not is_consumer_letter("")
    assert not is_consumer_letter(None)
    assert not is_consumer_letter("Page 1 of 3\n[illegible scan] SYNTHETIC")


def test_enclosure_in_any_letter_blocks_verify_when_only_letters_arrived():
    # two consumer letters, the second one says a statement is enclosed; nothing but letters arrived
    d = decide(**_verify_case("I was never late in March 2026.", extra_texts=("I have attached my bank statement.",),
                              claim_sources=("A1", "A3")))
    assert d.outcome == Outcome.ESCALATED and d.escalation_reasons == (CU,)
    f = next(f for f in d.firings if f.rule_id == GB2_RULE_ID)
    assert f.evidence_ids == ("EV-ATT-A3",) and "letter A3" in f.detail


def test_second_letter_is_not_a_received_document():
    # the old rule switched G-b2 off for any second attachment; a second letter no longer does
    d = decide(**_verify_case("Enclosed is my bank statement.", extra_texts=("I am writing again about March.",),
                              claim_sources=("A1", "A3")))
    assert d.outcome == Outcome.ESCALATED and any(f.rule_id == GB2_RULE_ID for f in d.firings)


def test_non_letter_attachment_counts_as_received():
    d = decide(**_verify_case("I was never late. Enclosed is my bank statement.", extra_attachment=True,
                              extra_texts=("I am writing again about March.",), claim_sources=("A1", "A3")))
    assert d.outcome == Outcome.VERIFIED_AS_REPORTED
    assert not any(f.rule_id in (GB2_RULE_ID, GB2_NO_CLAIMS_RULE_ID) for f in d.firings)


def test_letter_with_zero_claims_blocks_verify_with_no_claims_rule():
    d = decide(**_verify_case("I am upset about my account.", claim_sources=()))
    assert d.outcome == Outcome.ESCALATED and d.escalation_reasons == (CU,)
    f = next(f for f in d.firings if f.rule_id == GB2_NO_CLAIMS_RULE_ID)
    assert f.result == CU.value and f.evidence_ids == ("EV-ATT-A1",)
    assert f.detail.startswith(GB2_NO_CLAIMS_TEXT)
    assert GB2_NO_CLAIMS_TEXT == "we could not identify what the consumer contests, so a person reads it"


def test_one_silent_letter_among_several_blocks_verify():
    d = decide(**_verify_case("I was never late in March 2026.", extra_texts=("Thank you for my time.",),
                              claim_sources=("A1",)))
    assert d.outcome == Outcome.ESCALATED
    f = next(f for f in d.firings if f.rule_id == GB2_NO_CLAIMS_RULE_ID)
    assert f.evidence_ids == ("EV-ATT-A3",) and "letter A3" in f.detail


def test_statement_with_no_claims_is_not_a_silent_letter():
    d = decide(**_verify_case("I was never late in March 2026.", extra_attachment=True))
    assert d.outcome == Outcome.VERIFIED_AS_REPORTED
    assert not any(f.rule_id == GB2_NO_CLAIMS_RULE_ID for f in d.firings)


def test_no_claims_records_the_plain_reason_when_already_claim_unresolved_upstream():
    c = _verify_case("I am upset about my account.", claim_sources=())
    c["upstream_escalations"] = (CU,)      # the pipeline's no-claims guard
    d = decide(**c)
    assert d.escalation_reasons == (CU,)
    assert any(f.rule_id == GB2_NO_CLAIMS_RULE_ID and f.result == CU.value for f in d.firings)


def test_no_claims_is_a_note_on_an_otherwise_escalated_case():
    c = _verify_case("I am upset about my account.", claim_sources=())
    c["upstream_escalations"] = (EscalationReason.BREACHED,)
    d = decide(**c)
    assert d.escalation_reasons == (EscalationReason.BREACHED,)
    assert any(f.rule_id == GB2_NO_CLAIMS_RULE_ID and f.result == "NOTE" for f in d.firings)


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


_PLAIN_LETTERS = ["I was never late in March 2026.", "Please correct my account.", "I paid on time, every month.",
                  "Dear Sir or Madam,\nI am writing about my account.\nSincerely,"]


@st.composite
def letter_set(draw):
    """1-3 consumer letters (at least one says a document is enclosed, unless `silent_only`), each with or without
    a claim sourced from it, plus 0-1 non-letter attachments."""
    n = draw(st.integers(1, 3))
    texts = [draw(enclosure_letter()) if draw(st.booleans()) else draw(st.sampled_from(_PLAIN_LETTERS))
             for _ in range(n)]
    with_claims = [draw(st.booleans()) for _ in range(n)]
    statement = draw(st.booleans())
    return texts, with_claims, statement


@settings(max_examples=10_000, **SETTINGS)
@given(case=near_verify_case(), letters=letter_set())
def test_property_enclosure_or_silent_letter_never_verifies(case, letters):
    texts, with_claims, statement = letters
    assert all(is_consumer_letter(t) for t in texts)
    ev = [e for e in case["evidence"] if e.kind != "attachment"]
    ids = [f"L{i}" for i in range(len(texts))]
    ev += [make_evidence(f"EV-ATT-{a}", "attachment", "acdv", NOW, {"attachment_id": a, "extracted_text": t})
           for a, t in zip(ids, texts)]
    if statement:
        ev.append(make_evidence("EV-ATT-S1", "attachment", "acdv", NOW, {"attachment_id": "S1", "extracted_text": STATEMENT}))
    # the base case's claims, re-sourced to the letters that "yield" claims (the base keeps the same claims)
    srcs = [a for a, w in zip(ids, with_claims) if w]
    claims = [c.__class__(c.claim_id, c.text, c.quote, srcs[i % len(srcs)], c.span, c.claim_type, c.months,
                          c.finding, c.evidence_ids) for i, c in enumerate(case["claims"])] if srcs else []
    base = decide(**dict(case, evidence=[e for e in case["evidence"] if e.kind != "attachment"], claims=claims))
    with_letters = dict(case, evidence=ev, claims=claims)
    out = check_invariants(with_letters)                       # every B1 invariant still holds
    d = decide(**with_letters)
    sources = {c.source_id for c in claims}
    silent = any(a not in sources for a in ids)
    encl = (not statement) and any(enclosure_references([(a, t)]) for a, t in zip(ids, texts))
    if silent or encl:
        assert out != Outcome.VERIFIED_AS_REPORTED
    assert set(base.escalation_reasons) <= set(d.escalation_reasons)    # only adds an escalation
    if base.outcome == Outcome.VERIFIED_AS_REPORTED:
        if silent or encl:
            assert d.outcome == Outcome.ESCALATED and d.escalation_reasons == (CU,)
            assert any(f.rule_id in (GB2_RULE_ID, GB2_NO_CLAIMS_RULE_ID) and f.result == CU.value for f in d.firings)
        else:
            assert d.outcome == Outcome.VERIFIED_AS_REPORTED
    elif CU not in base.escalation_reasons:
        assert d.outcome == base.outcome and set(d.escalation_reasons) == set(base.escalation_reasons)


# ------------------------------------------------------------------ end to end (real pipeline, offline reader)
def _run(conn, tenant, tmp_path, sentence: str, *, with_statement: bool = False, seed: int = 20261208, idx: int = 3,
         replace_letter: list | None = None):
    d = generator.build_case(seed, idx, "ph_verify")
    m = d.acdv["disputed_months"][0]
    d.letter_sentences = d.letter_sentences[:-2] + [(sentence, None)] + d.letter_sentences[-2:]
    if replace_letter is not None:
        d.letter_sentences = list(replace_letter)
    if with_statement:
        d.extra_attachments.append(generator._bank_statement(d, m))
    d.expected = None
    env, acct, _ = generator.finish(d, seed, set())
    write_sor(tmp_path / "sor.jsonl", [acct], [env])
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


def test_e2e_letter_with_no_claims_escalates_with_plain_reason(conn, tenant, tmp_path):
    case, p = _run(conn, tenant, tmp_path, "", replace_letter=[("Dear Sir or Madam,", None),
                                                              ("I am writing about my account.", None),
                                                              ("Sincerely,", None)])
    assert case["state"] == "ESCALATED" and "CLAIM_UNRESOLVED" in case["escalation_reasons"]
    f = next(f for f in p["firings"] if f["rule_id"] == GB2_NO_CLAIMS_RULE_ID)
    assert f["result"] == "CLAIM_UNRESOLVED" and f["detail"].startswith(GB2_NO_CLAIMS_TEXT)


def test_ui_shows_the_no_claims_reason_in_plain_words(conn, tenant, tmp_path):
    """The Decision panel's "Triggered by" shows G-b2.NO_CLAIMS's own words, not "raised upstream"."""
    from disputes.domain import Role
    from disputes.web import casedata as cd, views
    case, _ = _run(conn, tenant, tmp_path, "", replace_letter=[("Dear Sir or Madam,", None),
                                                              ("I am writing about my account.", None),
                                                              ("Sincerely,", None)])
    b = cd.load_bundle(conn, tenant_id=tenant, case_id=case["case_id"])
    p = views.escalation_panel(conn, b, Role.SPECIALIST)
    assert p and p["evidence"].startswith(GB2_NO_CLAIMS_TEXT) and "raised upstream" not in p["evidence"]
