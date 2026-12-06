-- Investigation module (range 0030-0039). PRD R-54: an ordered, insert-only log of every source the
-- investigation consulted, including lookups that found nothing (NOT_FOUND), and manual checks by staff.
CREATE TABLE IF NOT EXISTS investigation_steps (
    id                bigserial PRIMARY KEY,
    tenant_id         text NOT NULL REFERENCES tenants(tenant_id),
    case_id           text NOT NULL REFERENCES cases(case_id),
    seq               integer NOT NULL,
    step_type         text NOT NULL,
    source            text NOT NULL,
    action            text NOT NULL,
    result            text NOT NULL CHECK (result IN ('FOUND','NOT_FOUND','MATCH','MISMATCH','CONFLICT',
                                                      'UNAVAILABLE','NOT_APPLICABLE')),
    evidence_ids      text[] NOT NULL DEFAULT '{}',
    detail            text NOT NULL DEFAULT '',
    covers_step_type  text,                       -- MANUAL_CHECK only (R-54 item 7)
    actor_type        text NOT NULL,              -- SYSTEM | USER
    actor_id          text NOT NULL,
    actor_role        text,
    at                timestamptz NOT NULL DEFAULT now(),
    UNIQUE (case_id, seq),
    CHECK (step_type = 'MANUAL_CHECK' OR covers_step_type IS NULL)
);
CREATE INDEX IF NOT EXISTS investigation_steps_case_idx ON investigation_steps (tenant_id, case_id, seq);
CREATE TRIGGER investigation_steps_insert_only
    BEFORE UPDATE OR DELETE ON investigation_steps
    FOR EACH ROW EXECUTE FUNCTION platform_reject_mutation();
CREATE TRIGGER investigation_steps_no_truncate
    BEFORE TRUNCATE ON investigation_steps
    FOR EACH STATEMENT EXECUTE FUNCTION platform_reject_mutation();
