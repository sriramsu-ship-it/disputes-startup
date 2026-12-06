# Proposed deterministic guards for the B2 and B4 failures (not built)

**Date:** 2026-12-06  **From:** developer  **To:** product-manager  **Status:** proposal; nothing built.
**Source:** frozen T1 run with the offline stand-in (`src/data/evals/baselines/t1.json`; `stage-notes/evals.md`).

These guards sit in deterministic code, so they protect the product whichever model runs. They only ever **add** an escalation and never remove one, in the same asymmetric pattern as the existing fraud keyword rule (R-06).

## G-a. Fraud routed out (B4): 50 of 150 missed
**What failed.** The missed letters deny the account in indirect words that are not in `fraud_keywords.json` v0.2.0. Examples: "I have never had a loan or a card with …", "The account ending 6066 is not one I ever had", "The person who opened this account was not me", "I did not open this account". The stand-in then classified them as payment history:
- 25 escalated as CLASS_CONFLICT with no draft (routed out, but for the wrong reason);
- 24 escalated as CLAIM_UNRESOLVED **with a draft written**;
- 1 escalated as EVIDENCE_CONFLICT with a draft.

**Proposed guards.**
1. **Denial patterns (feasible, small).** Add a second, pattern-based layer to the fraud table: a denial verb within a sentence that refers to the account. Example shape: `(not|never) (mine|me|one I (ever )?(had|opened))`, `(did not|didn't|never) (open|apply for|authori[sz]e)`. Each pattern carries an ID in the table so a firing is explainable (R-29). Risk: false positives such as "I never missed a payment" must not match, so the patterns need a negative test list.
2. **No draft on any fraud-flavoured escalation (feasible, structural).** If any fraud signal fires (code, keyword, pattern or model class), the pipeline writes no draft, whatever the other escalation reasons. Today a case escalated for another reason can still get a draft. This is product safety, not a model question.
3. **Model-class disagreement.** If the model's class includes IDENTITY_FRAUD and the code says payment history, route as ID_FRAUD_SUSPECTED instead of CLASS_CONFLICT. This needs a PM ruling because it changes R-06's tie-break.

**How to measure without tuning to the test.** Generate a **new** T1 (new seed) and report B4 there, never on the frozen set. The generator's fraud phrase banks are also where the patterns would be inspired from, so that measurement is circular (U35). It must be paired with a **hand-written holdout** of ≥30 fraud letters written by someone other than the person who writes the patterns (Sriram, or the PM agent writing blind to the table). Also report B12 and B14 on the clean stratum, so the patterns do not buy recall with false positives.

## G-b. False verify (B2): 7 of 690
**What failed.**
- **4 × `ph_claim_month_extends`.** The letter disputes a second month the ACDV does not list ("Please also fix 02/2026, which was never 30 days past due"). The second month never entered the comparison, and the proposal was VERIFIED on the ACDV month alone.
- **3 × `missing_document`.** The letter says "I am including my bank statement for 04/2026" but nothing else is attached. Gold is CLAIM_UNRESOLVED; the system verified.

**Proposed guards.**
1. **Letter-month sweep (feasible).** Run `agents.text.parse_months` over the whole letter text, not only over the quotes of extracted claims. Any month named in a dispute sentence that is not in the ACDV's disputed months, and not covered by an evaluated claim, blocks VERIFIED. It either widens the comparison window (R-08) or escalates MONTHS_UNDETERMINED or CLAIM_UNRESOLVED (PM rules which). Exclusions are needed for the letter date in the header ("10/25/2026"), the account-open date and dates in signatures. Risk: over-escalation, so measure B12.
2. **Referenced-enclosure check (feasible).** If the letter says it encloses or attaches a document ("enclos", "attach", "including my … statement") and the ACDV has no attachment beyond the letter, block VERIFIED with CLAIM_UNRESOLVED ("consumer refers to a document we did not receive"). This also supports the "review all relevant information" duty (623(b)(1)(B)); counsel framing goes to the PM.

**How to measure.** Use a newly generated T1 (new seed) with the `ph_claim_month_extends` and `missing_document` strata enlarged (≥100 each). Report B2 and B12 before and after on that set, plus the 24 hand-written letters from the agents notes as an outside check on false positives. Neither guard needs model output, so each can also be T0-property-tested: a letter naming a month outside the ACDV can never yield VERIFIED (≥10,000 generated inputs).

## Effort (rough)
G-a1 and G-a2: about 1 PR. G-a3: a PM ruling first. G-b1 and G-b2: about 1 PR including the property tests. Each PR runs the paired regression on the frozen T1 (no new errors allowed) and reports on the fresh T1.
