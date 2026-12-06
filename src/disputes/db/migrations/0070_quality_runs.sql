-- R-59 quality scorecard. One row per stored Stage 4 run (T1 + T2 result files from `python -m evals run
-- --save`), imported by `disputes.cli import-quality-run`. Platform-wide, not per tenant: the runs use
-- synthetic sets only. The floors are stored with each run (PM ruling 2026-12-06), so the page shows each
-- floor as it stood for that run even if Appendix B changes later. A RUNNING row is a run that has started
-- and is not yet complete; the page keeps showing the last COMPLETE run.
CREATE TABLE quality_runs (
    run_id       text PRIMARY KEY,
    status       text NOT NULL CHECK (status IN ('RUNNING', 'COMPLETE')),
    started_at   timestamptz NOT NULL,
    completed_at timestamptz,
    facts        jsonb NOT NULL DEFAULT '{}'::jsonb,
    floors       jsonb NOT NULL DEFAULT '{}'::jsonb,
    measures     jsonb NOT NULL DEFAULT '{}'::jsonb,
    source       jsonb NOT NULL DEFAULT '{}'::jsonb,
    imported_at  timestamptz NOT NULL DEFAULT now(),
    imported_by  text NOT NULL,
    CHECK ((status = 'COMPLETE') = (completed_at IS NOT NULL))
);
CREATE INDEX quality_runs_completed ON quality_runs (completed_at DESC) WHERE status = 'COMPLETE';
