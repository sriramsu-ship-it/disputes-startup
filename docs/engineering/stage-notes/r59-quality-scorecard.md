# R-59 Quality scorecard

Spec: `docs/product/roadmap-2026-12.md` §4 R-59 (AC-59.1 to 59.4) and the PM ruling that floors are stored with each run. Design: `docs/ux/r56-r57-r59-design-notes.md` (UX-59.1 to 59.6). Synthetic only.

## Built
- **Stored runs** (migration 0070, `quality_runs`, platform-wide). A run is the T1 result plus the T2 result of the same code version, from `python -m evals run --tier t1|t2 --save`. `--save` now also writes a stripped copy (no per-case observations) to `src/data/quality/`.
  - Import: `python -m disputes.cli import-quality-run --t1 F [--t2 F]`, or `--dir src/data/quality`. Idempotent; one `QUALITY_RUN_IMPORTED` audit event (tenant `ops`).
  - `--started RUN_ID` records a run in progress; the page then says "A newer run started HH:MM UTC and is not included."
  - At import we compute the exact two-sided 95% interval (Clopper-Pearson) and "meets floor", and copy Appendix B's floors into the row. The page shows only stored values.
  - The demo bootstrap imports `src/data/quality/` (the 2026-12-06 stand-in run), and the Docker image copies it.
  - The platform never imports `evals` (the image does not ship it) and reads no labels.
- **Page** `/ops/quality` (SUPERVISOR, ADMIN, AUDITOR; nav link "Quality"):
  - The caveat block comes first.
  - The title is "Quality on frozen run <id>: N of M measures meet their floor".
  - The run facts are the datasets and sizes, the model ID (with a stand-in tag), short prompt hashes (full hash on hover) and the rules version.
  - The measures table shows Result "k of n (x%)", the 95% interval, the floor text, and Yes or No in words.
  - The decorative interval chart (`aria-hidden`) shows the bar, dot and floor tick. The trend dots cover the last 5 runs, with their values in hidden text.
  - Definitions sit in a closed `<details>`.
- **One-page PDF** `/ops/quality.pdf`: same body, the caveat at the top and in the footer, full hashes and trend values printed, letter landscape. It returns 503 if no headless Chromium is available (same as the package PDF).
- **Roles:** any other role (CLIENT_VIEWER, SPECIALIST) gets the standard 403, and an `ACCESS_DENIED` audit event is written.

## Review changes (PM and UX on #38)
- **PM:** the table's bound is Appendix B's one-sided 95% bound: upper for error rates, lower for catch rates. That is the figure the floors use. The two-sided Clopper-Pearson interval appears only under the definitions. A test covers B3 at 150 of 150: the one-sided bound of 98.0% meets the floor while the two-sided lower end is 97.6%, and the headline shows 98.0%.
- **UX:**
  - The title reads "N of M measured meet their floor · K not measured yet".
  - Each verdict has a generated line naming the deciding test ("3 missed; the floor allows none.", "Upper bound 1.9% is above 0.5%.").
  - Each row has its own scale (the smallest round window holding the result, bound and floor), with end values printed.
  - The trend column is headed "Last 5 runs" and shows "First run" until there are two runs.
  - The PDF has a hash table, definitions at 8 pt or larger, and no disclosure marker. It is still one page.

## Decisions to check
- **B7 is not measured.** It is the founder's read of ≥100 drafts (Appendix B), so no automated run carries it. The row shows "Not measured yet" with its floor and no figures, and the title counts measured rows only ("0 of 5"). This needs PM confirmation.
- **B7 is confirmed by the PM** (2026-12-06).
- **All rows carry "stand-in"** while the run's model is `offline-stand-in`. B12 is model-dependent per PRD §12 Stage 4 (B10-B16).

## Tests
`src/tests/test_quality.py` (22).
