# Blind fraud holdout v1 (PM-written, 2026-12-08)

Purpose: measure the fraud signal (R-06 asymmetric rule, guards G-a1/G-a2) on letters written outside the generator.

- `letters.jsonl`: 36 FRAUD letters (HF-*) and 24 hard NOT_FRAUD negatives (HN-*): payment-history, balance and status disputes, several using fraud-adjacent words ("did not authorize", "don't recognize", "fraud alert").
- Written by the product-manager agent **without opening `fraud_keywords.json`** or the generator's fraud phrasings. Caveat: the author is also an AI model, so style may still overlap with model-written patterns; a human-written set (Sriram or practitioners) is the stronger test.
- All text is synthetic; no names, numbers or real consumer data.

Rules of use:
1. **Measure only.** Never edit `fraud_keywords.json`, prompts or rules by reading these letters. A pattern change justified by a miss here invalidates the set; write v2 before re-measuring.
2. Report: FRAUD routed out (ID_FRAUD_SUSPECTED, no draft) x/36 with the one-sided 95% lower bound; NOT_FRAUD falsely routed as fraud y/24.
3. Expected outcome for NOT_FRAUD letters is anything except ID_FRAUD_SUSPECTED.
4. R-34: no text from this set may enter the prompt library.
