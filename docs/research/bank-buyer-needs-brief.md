# What banks need from a furnisher disputes platform: research brief

**Date:** 2026-12-06  **Author:** market-research  **For:** product-manager (roadmap gap analysis), developer (FYI)
**Question:** What do banks and other furnishers require and evaluate when they buy dispute handling (software or a managed service), and where does our product stand?
**Builds on, does not repeat:** `docs/research/regulatory-and-enforcement-landscape.md`, `competitive-landscape.md`, `wedge-segments-and-buyers.md` (all 2026-10-19), and the verification log in `docs/reference/furnisher-dispute-primer.md`. This brief adds what changed since 2026-10-19 and answers the PM's five questions. **Not legal advice; items marked (counsel) need FCRA counsel review.**

## Bottom line
1. **Coverage is the biggest gap, not features.** The best primary figure (CFPB, Q4 2011) says **33% of e-OSCAR disputes claim the account is not the consumer's**, 15% claim tradeline data is inaccurate, about 4% concern the balance and about 4% are unrecognised collections [S1, A, dated]. A payment-history-only tool touches a slice of the 15%. A bank will judge us on the share of its queue we can work, so **ownership / "not mine" (non-fraud) and account status are the next categories that matter most**; identity theft stays human-led but needs a compliant handoff (605B block, 623(a)(6)).
2. **Banks buy defensibility, evidenced by the record.** The case that most shapes defense practice is *Suluki v. Credit One* (2d Cir., 2025-05-28): a reasonable, not perfect, investigation wins when the file shows the multistep review (ACDV and image, fraud and red-flag checks, transaction history, external data) [S2, B]. Debt-collector furnishers were cited for automated responses that "reviewed only their own systems of record" [S3, A]. Our cited-evidence record is the right differentiator; it must show **what was checked, not just what was decided**.
3. **Exam findings are about the loop after the answer**, which we do not yet build: correcting and propagating to every CRA, not refurnishing blocked or deleted data, written 1022.42 procedures (frivolous handling, dispute-code replacement, QA), and root-cause fixes. Errors persisted "for over a year on average" at card furnishers [S3, A].
4. **Vendor admission is gated by third-party risk, not model risk.** The April 2026 interagency model risk guidance **excludes generative and agentic AI** and focuses on banks over $30B [S4, B]; LLM drafting will be reviewed under general governance and the 2023 third-party risk guidance [S5, A]. Expect SOC 2 Type II, SSO/MFA, data location, subcontractor (LLM provider) approval, audit and exam access, BCP, complaint handling and termination/data-return clauses.
5. **Competition moved.** Two furnisher-side AI products now exist: **Bridgeforce AI Resolution Engine** (in pilot, analyst decision support plus response-quality review, Equifax partnership link) [S6, A own page] and **Bloom Credit** (e-OSCAR handling, FCRA timelines, propagation to all three CRAs, "audit-ready", SOC 2 Type II; no AI claimed) [S7, A own page]. PMG Case Central still claims no AI [S8]. Our claimed "empty quadrant" (high-depth, software) now has an entrant.

**Confidence:** High on statute, regulation and e-OSCAR release notes (A). Medium on enforcement direction (fast-moving). Low on category mix and direct-dispute volume at today's banks: the only primary data is from 2004-2011.
**What would change this:** a current e-OSCAR or CDIA dispute-code distribution (would re-rank categories); design-partner data on direct-vs-ACDV mix; a bank vendor-risk questionnaire from a real prospect; Bridgeforce publishing pilot results.

## What changed since the 2026-10-19 research
| Change | Date | Why it matters to a buyer | Source, grade |
|---|---|---|---|
| CFPB closed 83% of open exams, dropped 57% of enforcement cases, one new enforcement action since its new priorities; staff down ~40%; 67% RIF proposed (in litigation) | GAO, 2026-12-01 | Federal exam risk is low for now; prudential regulators, states and private litigation carry the pressure | [S9] A |
| CFPB complaint portal now requires consumers to dispute with the CRA first (attest, wait 45 days); banks (CBA) asked for the same rule for furnishers | Mar 2026 | Complaints may be routed back into formal disputes, raising ACDV/direct volume; complaints alone may not trigger 623(b) duties (*Robinson v. LendingClub*, D. Md., Oct 2026) | [S10] B, [S11] B |
| Credit reporting complaints: 10.8M of 12.2M CFPB complaints (Jan 2025-Jun 2026), 600K+ covered complaints in the last month; avg 6.6 disputed items per complaint; CFPB flags possible "credit washing" | CFPB 611(e) report, Dec 2026 | Mass, templated, multi-item disputes are the growth segment; buyers want CRO/duplicate detection | [S12] A |
| FCRA filings +37.4% Jan-Nov 2025 vs 2024 (WebRecon via Troutman) | Jan 2026 | Litigation remains the strongest driver for ACDV quality | [S13] B |
| Revised interagency Model Risk Management guidance replaces SR 11-7 / OCC 2011-12; GenAI excluded; "most relevant" above $30B; vendor models still in scope; RFI on AI planned | 2026-04-17 | Model risk is a smaller blocker than assumed for regional banks; general AI governance questions remain | [S4] B (primary: OCC Bulletin 2026-13, Fed SR 26-2, not read) |
| CFPB interpretive rule: FCRA broadly preempts state laws on credit report content (withdrew 2022 rule) | 2025-10-28 | Fewer state-specific content rules to encode; states still enforce FCRA (counsel) | [S14] A |
| e-OSCAR 2026 releases: response-code 12/13 definitions changed (eo2026.07, Sep); account-number validation on API responses (eo2026.09, Nov); CRAs can send ACDVs through API Services (eo2026.10, Nov); Operator Name shown as "Submitted By" on response PDFs (eo2026.04) | 2026 | Integration must track monthly e-OSCAR change; "who submitted" is now visible on the record, which matters for AI-assisted responses (U42) | [S15] A |
| Metro 2: new Special Comment Code **DS** (debt settlement), expected usable Q2 2027 | 2026-07-01 | Correction logic and code tables must be versioned | [S16] B |

## Answers to the PM's five questions
### 1. Share of volume by category (coverage %)
| Category | Best figure | Grade |
|---|---|---|
| Not mine (error or identity theft) | **33%** of e-OSCAR disputes, Q4 2011 | A, dated [S1] |
| Tradeline information inaccurate (status, payment history, dates) | **15%** | A, dated [S1] |
| Current balance | **~4%** | A, dated [S1] |
| Unrecognised collections | **~4%** | A, dated [S1] |
| Remainder (personal info, inquiries, public records, generic codes) | ~44%, not broken out; 30-40% of one group's disputes got generic "catch-all" codes (2006) | B, dated [S17] |
| Consumer-stated reasons (GAO survey, 2006): someone else's info 17%, payment history 14%, late payments 14%, balance 7%, ID theft 2% | | B, dated [S17] |
| Collections share of all disputes: ~40%; dispute rate per tradeline: bank/retail card 0.17%, auto 0.27%, collections 1.06% | | A, dated [S1] |
**Read-across (opinion):** for a bank card or auto book, payment history plus account status plus balance plausibly make up most of the non-ownership volume, but ownership claims are the single largest code group. Today's coverage is probably **well under a quarter of a bank's queue** (assumption; test with design-partner dispute-code counts, U18). No current (post-2015) public distribution exists; ask e-OSCAR/CDIA through a partner.

### 2. Direct disputes (Reg V 1022.43)
- **Volume:** no reliable public split. 2006 GAO survey: 32% of disputing consumers went only to the CRA, 29% only to the creditor, 30% to both [S17, B, dated]. Furnishers then said most disputes come via CRAs. Unknown today (new U-item below).
- **What the tool must do (eCFR, current to 2026-10-23) [S18, A]:**
  - Sufficiency check against (d): account identifier, name/address/phone, specific information disputed and basis, supporting documents reasonably required.
  - Investigate, review **all relevant information the consumer provided**, and **report results to the consumer** within the 611(a)(1) period (30 days, +15 in limited cases). Results letter generation and proof of sending are required outputs.
  - If inaccurate: **promptly notify each CRA** that received it and send the correction (Metro 2 / AUD path).
  - Frivolous or irrelevant (insufficient info, substantially the same as a prior dispute with no new information, or a (b) exception including CRO-sourced disputes): send notice **within 5 business days of the determination**, by mail (or another authorised means), **with reasons and the information needed** to investigate. Needs a duplicate-match against prior direct **and** ACDV disputes, and a reason-coded notice template.
  - While a direct dispute is open, furnish with the dispute flag: 623(a)(3) bars furnishing disputed information without notice that it is disputed [S19, A]. CFPB found furnishers failing this [S3 2024 issue, A in primer log]. Requires compliance condition code handling (XB-type) and clearing on close.
- **Exam weakness to design against:** card furnishers' written procedures did not adequately cover "the identification and handling of frivolous or irrelevant disputes" [S3, A].

### 3. What banks get wrong (2023-2026 exam findings, orders, cases)
| Failure | Evidence | Product implication |
|---|---|---|
| Automated responses checking only the furnisher's own SoR when it cannot confirm the data; agents deleting when clients don't respond | SH Issue 37, 2025-01-06, §2.2.2 [S3] A | Record which sources were checked; escalate "cannot verify" rather than verify or auto-delete |
| No procedures for ID-theft block notifications; repeated refurnishing of blocked data | SH 37 §2.2.1 [S3] A | Block registry that suppresses refurnishing across Metro 2 cycles (623(a)(6)) |
| Written policies missing: frivolous handling, dispute-code replacement, QA; inaccuracies persisting >1 year; rejected CRA files undetected | SH 37 §2.2.3 [S3] A | 1022.42 policy pack plus QA sampling and Metro 2 reject monitoring |
| Not correcting known errors promptly (DOFD, paid-in-full, deletions); not notifying CRAs of direct disputes; demanding more than Reg V requires | SH 32, Spring 2024 [primer log] A | Correction propagation to all CRAs; sufficiency check limited to 1022.43(d) |
| Inaccurate furnishing and failure to investigate within 30 days ($20M penalty + $7.76M redress) | TD Bank order, Sep 2024 [prior research] B | Deadline clocks are table stakes |
| Reasonable investigation judged on the documented steps, not the outcome | *Suluki*, 2d Cir. 2025 [S2] B | Step-by-step investigation log, exportable per case |
| "Objectively and readily verifiable" legal disputes must be investigated | *Roberts*, 4th Cir. 2025 [prior research] B | Do not route all "legal" disputes out of scope |
| Root cause: "identifying trends and root causes of reporting inaccuracies" named a top challenge by 50% of surveyed furnishers | PMG/CDIA survey 2025 [S20] C/B | Systemic-issue analytics is a differentiator, not table stakes |

### 4. What a bank requires of a vendor or service provider
Primary frame: **Interagency Guidance on Third-Party Relationships, 2023-06-09** (OCC, Fed, FDIC) [S5, A]. Contract topics include indemnification and liability limits, insurance, customer complaints, subcontracting, foreign-based third parties, default and termination, and regulatory supervision (examiner access to the vendor); ongoing monitoring covers audit results, information security, incident response, continuity testing, subcontractor reliance and complaints. A managed service is also examinable by bank regulators (12 USC 1867(c), already U41).
| Requirement | Table stakes or differentiator | Basis |
|---|---|---|
| SOC 2 Type II (Bloom advertises it) | Table stakes for software; expect it for a service too | [S7] A (competitor), U46 |
| SSO (SAML/OIDC), MFA, role-based access, tenant isolation | Table stakes | Guidance §monitoring: information security [S5]; opinion |
| Data location (US), encryption, retention and return/destruction on exit | Table stakes | [S5] contract: default and termination |
| Subprocessor approval, including the LLM provider and its retention terms | Gating for us specifically | [S5] subcontracting; ADR-006, U7 |
| Onshore vs offshore analysts disclosed | Gating for some banks | [S5] foreign-based third parties; U40 |
| BCP/DR, incident notification SLA | Table stakes | [S5] |
| Examiner and auditor access to records; per-case export | Table stakes; quality of export is a differentiator | [S5] regulatory supervision; Reg V App. E III(c) records [primer log] |
| AI governance pack: intended use, human-in-the-loop, eval results, change control, monitoring | Differentiator now (GenAI is outside MRM guidance, so banks will ask ad hoc) | [S4] B |
| Model risk validation (if bank >$30B or tool deemed a "model") | Usually not gating for regional banks; deterministic rules are outside the new "model" definition | [S4] B |
| Complaint handling and escalation into the bank's process | Required contract term | [S5] |
**Opinion:** design partners will ask for SOC 2 Type II before production data; it takes ~12 months of observation (prior project note). Start readiness now if a pilot is the 2027 goal (founder decision).

### 5. Incumbents: Metro 2 corrections, reporting and analytics
| Capability | e-OSCAR UI | PMG Case Central | Bloom | Bridgeforce | In-house / BPO | Read |
|---|---|---|---|---|---|---|
| ACDV receive and respond | Yes | Not stated | Yes ("through e-OSCAR") | Not stated | Yes | Table stakes |
| Correction carried on ACDV response; AUD for corrections outside a dispute | Yes (ACDV response, AUD; linked AUD notifications from eo2026.07) | Not stated | "Corrections pushed to all three bureaus" | Not stated | Yes | Table stakes |
| Metro 2 file correction / next-cycle consistency | No | No | Yes (furnishing is core) | DQS scanner, "up to 90% fewer furnishing discrepancies" (vendor claim) | Yes, manually | Differentiator for us if we close the loop |
| Deadline / SLA tracking | Due dates only | Yes | "Automated FCRA timelines" | Not stated | Spreadsheets common | Table stakes |
| Audit trail | Operator activity report, CSV export (eo2026.05) | "Automated audit trail" | "Audit-ready" | "Clearer audit trails" | Varies | Table stakes; **evidence-level citations** are the differentiator |
| Analytics / root cause | "Insights by e-OSCAR" reports (Jul 2025) | QC monitoring | Not stated | Response-quality review of 100% of agent responses | Rare | Differentiator |
| AI drafting / decision support | No | No | No | Yes (pilot) | BPO "AI-enabled" claims | Differentiator, now contested |
Sources: [S6][S7][S8][S15][S21]; e-OSCAR Insights from prior research. "Not stated" = absent from the vendor's own page, not proof of absence.

## Recommendations to product (opinion; PM decides)
1. Re-rank coverage by queue share: add **account status** and **balance** investigation, then **non-fraud ownership** ("not mine", mixed file) using SoR plus identity-match evidence, keeping ID theft as a handoff with a 605B block workflow.
2. Treat the **post-decision loop** as must-have before live use: correction propagation to every CRA, AUD, dispute-flag set/clear, block registry, next-cycle Metro 2 consistency check (the PRD already flags 623(b)(1)(D) as required before live use).
3. Make the **investigation log** (sources checked, results, gaps) a first-class part of the record, modelled on what *Suluki* credited.
4. Ship a **direct-dispute triage** module: 1022.43(d) sufficiency, duplicate match across channels, 5-business-day frivolous notice with reasons, results letter.
5. Build a **vendor-risk pack** (SOC 2 plan, subprocessors, data flow, AI governance and eval summary, examiner access) as a sales artifact; it is the first gate at every bank.
6. Position against Bridgeforce and Bloom on **measured quality** (published eval error rates), not on "AI" or "audit trail", which both now claim.

## New unknowns (for UNKNOWNS.md)
- **Current dispute-code distribution** at banks by product (replaces 2011 figures). Test: design-partner e-OSCAR report counts.
- **Direct vs ACDV volume** at banks today. Test: partner data; PMG survey has no split.
- **Bridgeforce pilot results and customers.** Test: watch their page; request a demo as a prospect without misrepresentation.
- **Whether OCC Bulletin 2026-13 / SR 26-2 treats LLM drafting tools as models** (read primary text). Developer or research, 1 hour.

## For counsel
1. Whether *Robinson v. LendingClub* (complaints do not trigger 623(b)) changes how complaint-routed disputes should be handled.
2. Whether the e-OSCAR "Submitted By" operator display affects liability allocation for AI-drafted, human-submitted responses (ties to U42, prior counsel item 3).
3. Scope of the 2025 preemption interpretive rule for state furnishing obligations (state AG enforcement of FCRA itself remains).

## Sources (accessed 2026-12-06 unless noted)
- S1 CFPB, Key Dimensions and Processes in the U.S. Credit Reporting System, Dec 2012, pp. 4, 29, 31. https://files.consumerfinance.gov/f/201212_cfpb_credit-reporting-white-paper.pdf
- S2 *Suluki v. Credit One Bank*, No. 23-721 (2d Cir. 2025-05-28), via Consumer Financial Services Law Monitor. https://www.consumerfinancialserviceslawmonitor.com/2025/06/second-circuit-explains-reasonable-investigation-standard-in-identity-theft-case-under-fcra/ ; opinion: https://ww3.ca2.uscourts.gov/decisions/isysquery/72062424-9fcc-4270-a7a3-8ca7bb3f7d0b/1/doc/23-721_opn.pdf
- S3 CFPB Supervisory Highlights Issue 37 (Winter 2024), 90 FR 607, 2025-01-06, §2.2. https://www.govinfo.gov/content/pkg/FR-2025-01-06/html/2024-31670.htm
- S4 Orrick, "Agencies Overhaul Model Risk Management Guidance for Banks", Apr 2026. https://www.orrick.com/en/Insights/2026/04/Agencies-Overhaul-Model-Risk-Management-Guidance-for-Banks-Heres-What-Changed ; primary: https://www.occ.gov/news-issuances/bulletins/2026/bulletin-2026-13.html , https://www.federalreserve.gov/supervisionreg/srletters/sr2602.htm
- S5 Interagency Guidance on Third-Party Relationships: Risk Management, 88 FR, 2023-06-09. https://www.govinfo.gov/content/pkg/FR-2023-06-09/html/2023-12340.htm ; SR 23-4 https://www.federalreserve.gov/supervisionreg/srletters/SR2304.htm
- S6 Bridgeforce Data Solutions, AI Resolution Engine (page modified 2026-09-15). https://bridgeforcedatasolutions.com/ai-resolution-engine/
- S7 Bloom Credit, Credit Dispute Management. https://bloomcredit.io/products/credit-dispute-management/
- S8 PMG Case Central. https://pmg.net/case-central-dispute-investigation-saas
- S9 GAO-27-108672, CFPB: Significant Changes to Agency Priorities and Workforce, 2026-12-01. https://www.gao.gov/products/gao-27-108672
- S10 CBA comment, Docket CFPB-2026-0100, 2026-03-02. https://consumerbankers.com/wp-content/uploads/2026/03/CBA-Comment-Docket-No-CFPB20260100.pdf
- S11 AccountsRecovery.net, *Robinson v. LendingClub Bank* (D. Md.), 2026-10-19. https://www.accountsrecovery.net/2026/10/19/cfpb-complaints-dont-trigger-furnisher-dispute-duties-judge-rules/
- S12 CFPB FCRA 611(e) report, Dec 2026. https://files.consumerfinance.gov/f/documents/cfpb_fcra-611-e-report_2026-12.pdf
- S13 Bloomberg Law (Troutman Pepper Locke), 2026-01-29. https://news.bloomberglaw.com/legal-exchange-insights-and-commentary/credit-reporting-litigation-to-rise-further-given-state-laws
- S14 CFPB, FCRA Preemption of State Laws, 90 FR 48710, 2025-10-28. https://www.federalregister.gov/documents/2025/10/28/2025-19671/fair-credit-reporting-act-preemption-of-state-laws
- S15 e-OSCAR release notes, 2026. https://www.e-oscar.org/release-notes
- S16 Consumer Financial Services Law Monitor, Metro 2 DS code, 2026-07-01. https://www.consumerfinancialserviceslawmonitor.com/2026/07/cdia-and-metro-2-approve-new-special-comment-code-for-debt-settlement/
- S17 FTC/Federal Reserve, Report to Congress on the FCRA Dispute Process, Aug 2006. https://www.federalreserve.gov/boarddocs/rptcongress/fcradispute/fcradispute200608.htm
- S18 12 CFR 1022.43 (eCFR, up to date as of 2026-10-23). https://www.ecfr.gov/current/title-12/chapter-X/part-1022/subpart-E/section-1022.43
- S19 15 U.S.C. 1681s-2(a)(3) (Cornell LII). https://www.law.cornell.edu/uscode/text/15/1681s-2
- S20 PMG/CDIA furnisher dispute survey, Feb 2025. https://pmg.net/wp-content/uploads/PMG-FF-Dispute-Mgmt-02-10-25.pdf
- S21 Bridgeforce, Credit Dispute Trends Q2 2026, 2026-08-05. https://bridgeforcedatasolutions.com/credit-dispute-trends-q2-2026/
- Also seen, not relied on: Quavo "Aria" AI analyst (2026-03-31) is card-transaction (Reg E/Z) disputes, not FCRA; an adjacent player that could expand. https://www.quavo.com/news/quavo-unveils-industrys-first-ai-powered-analyst-delivering-end-to-end-24-7-dispute-automation/

## Self-review
- Facts graded and cited; opinions and assumptions labelled. Yes.
- Regulatory items checked against primary text where used for requirements (1022.43, 1681s-2(a)(3), SH 37, e-OSCAR notes). Model-risk primary text **not** read (B via law firm). Add to primer verification log on commit.
- No invented statistics; dated figures flagged as dated. No consumer data.
