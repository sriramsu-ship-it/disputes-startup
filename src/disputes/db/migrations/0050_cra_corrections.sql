-- R-56 correction propagation and tracker. One row per CRA furnished (ACDV_RESPONSE for the CRA that sent
-- the dispute, AUD_STUB placeholder for every other CRA, never sent) plus one SOR_UPDATE_INSTRUCTION row
-- for the client's system of record, per final approval of MODIFY or DELETE. Every create and state change
-- is also an audit event (CORRECTION_GENERATED / CORRECTION_STATE_CHANGED); this table is the index.
CREATE TABLE cra_corrections (
    correction_id    text PRIMARY KEY,
    tenant_id        text NOT NULL REFERENCES tenants(tenant_id),
    case_id          text NOT NULL REFERENCES cases(case_id),
    package_version  integer NOT NULL,
    cra              text,
    channel          text NOT NULL CHECK (channel IN ('ACDV_RESPONSE', 'AUD_STUB', 'SOR_UPDATE_INSTRUCTION')),
    outcome          text NOT NULL CHECK (outcome IN ('MODIFY', 'DELETE')),
    changes          jsonb NOT NULL,
    record           jsonb NOT NULL,
    effective_cycle  text,
    expected_file_date date,
    state            text NOT NULL DEFAULT 'GENERATED'
                     CHECK (state IN ('GENERATED', 'CONFIRMED_NEXT_CYCLE', 'MISMATCH_NEXT_CYCLE', 'CANCELLED')),
    state_at         timestamptz NOT NULL DEFAULT now(),
    state_by         text NOT NULL,
    state_role       text,
    state_reason     text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    CHECK ((channel = 'SOR_UPDATE_INSTRUCTION') = (cra IS NULL)),
    CHECK (state <> 'CANCELLED' OR length(btrim(coalesce(state_reason, ''))) >= 10)
);
CREATE INDEX cra_corrections_case ON cra_corrections (tenant_id, case_id);
CREATE INDEX cra_corrections_open ON cra_corrections (tenant_id) WHERE state IN ('GENERATED', 'MISMATCH_NEXT_CYCLE');
