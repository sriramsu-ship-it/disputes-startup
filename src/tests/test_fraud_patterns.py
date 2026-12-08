"""G-a1 (PM 2026-12-08): account-denial patterns in fraud_keywords v0.3.0. Each pattern fires on its own example
and on indirect denials; none fires on ordinary payment-history letters. SYNTHETIC ONLY: every sentence is made up.
The positive list is from proposed-guards-b2-b4.md, not from the generator's phrase banks."""
from __future__ import annotations

import pytest

from disputes import reference
from disputes.agents.classify import fraud_keyword_hits

PATTERNS = reference.load("fraud_keywords")["patterns"]

POSITIVE = [
    "I did not open this account.",
    "I never applied for this credit card.",
    "I didn't take out the loan you are reporting.",
    "The account ending 6066 is not one I ever had.",
    "That card wasn't one I opened.",
    "I have never had a loan or a card with Example Bank.",
    "I've never had any account with your company.",
    "The person who opened this account was not me.",
    "Someone opened this card in my name last year.",
    "I don't recognize this loan at all.",
    "This is not my card.",
]
NEGATIVE = [
    "I never missed a payment on this account.",
    "I did not pay late in June 2026; my bank statement shows the payment cleared.",
    "This is not my fault; the bank lost my payment.",
    "I did not open your letter until today, sorry for the delay.",
    "I never had a late payment on this account with you.",
    "The account is mine and I have paid on time every month.",
    "Please report the account in my name correctly.",
    "I never had any problem with this account before last spring.",
    "I opened this account in 2019 and have always paid.",
    "I never had a 30 day late payment in my life.",
    "Please ignore my earlier letter; I made a mistake about the month.",
    "My card was not charged the late fee you mention.",
    "I recognize this account, but the June 2026 late mark is wrong.",
    "I did not open the envelope with the statement until the due date had passed.",
]


@pytest.mark.parametrize("p", PATTERNS, ids=lambda p: p["id"])
def test_each_pattern_fires_on_its_example(p):
    assert f"pattern:{p['id']}" in fraud_keyword_hits([p["example"]])


@pytest.mark.parametrize("text", POSITIVE)
def test_indirect_denials_are_fraud_signals(text):
    assert fraud_keyword_hits([text]), text


@pytest.mark.parametrize("text", NEGATIVE)
def test_payment_history_letters_do_not_fire(text):
    assert fraud_keyword_hits([text]) == (), text


def test_patterns_have_unique_ids_and_the_table_is_versioned():
    t = reference.load("fraud_keywords")
    ids = [p["id"] for p in t["patterns"]]
    assert len(ids) == len(set(ids)) and t["table_version"] == "0.3.0" and t["verified"] is False
