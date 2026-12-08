-- R-62 identity-theft block registry (roadmap-2026-12.md §4b). One row per block; status ACTIVE or RELEASED.
-- Recording and release are SUPERVISOR-only and each is an audit event (BLOCK_RECORDED, BLOCK_RELEASED) carrying
-- the old and new state. A release is never automatic. Synthetic data only.
CREATE TABLE account_blocks (
    block_id          bigserial PRIMARY KEY,
    tenant_id         text NOT NULL REFERENCES tenants(tenant_id),
    account_number    text NOT NULL,
    cras              text[] NOT NULL CHECK (cardinality(cras) >= 1),
    scope             text NOT NULL CHECK (scope IN ('TRADELINE', 'FIELDS')),
    fields            text[] NOT NULL DEFAULT '{}',
    ph_from           text,                       -- first blocked payment-history month (YYYY-MM), FIELDS only
    source            text NOT NULL CHECK (source IN ('CRA_605B_NOTICE', 'CONSUMER_ID_THEFT_REPORT', 'CLIENT_DECISION')),
    reference         text NOT NULL CHECK (length(btrim(reference)) >= 1),
    received_date     date NOT NULL,
    note              text,
    case_id           text REFERENCES cases(case_id),
    recorded_by       text NOT NULL,
    recorded_at       timestamptz NOT NULL DEFAULT now(),
    status            text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'RELEASED')),
    released_by       text,
    released_at       timestamptz,
    release_reason    text,
    release_reference text,
    CHECK (scope = 'TRADELINE' OR cardinality(fields) >= 1),
    CHECK (status = 'ACTIVE' OR (released_by IS NOT NULL AND length(btrim(release_reason)) >= 10
                                 AND length(btrim(release_reference)) >= 1))
);
CREATE INDEX account_blocks_active ON account_blocks (tenant_id, account_number) WHERE status = 'ACTIVE';

-- Blocked-data alerts reuse the R-57 alert row: no correction, a block instead; a block recorded without a
-- case has no case.
ALTER TABLE reporting_alerts ALTER COLUMN correction_id DROP NOT NULL;
ALTER TABLE reporting_alerts ALTER COLUMN case_id DROP NOT NULL;
ALTER TABLE reporting_alerts ADD COLUMN block_id bigint REFERENCES account_blocks(block_id);
ALTER TABLE reporting_alerts DROP CONSTRAINT reporting_alerts_kind_check;
ALTER TABLE reporting_alerts ADD CONSTRAINT reporting_alerts_kind_check
    CHECK (kind IN ('REVERTED', 'MISSING', 'REAPPEARED', 'BLOCKED_DATA'));
ALTER TABLE reporting_alerts ADD CONSTRAINT reporting_alerts_subject
    CHECK ((kind = 'BLOCKED_DATA') = (block_id IS NOT NULL AND correction_id IS NULL));
CREATE UNIQUE INDEX reporting_alerts_one_open_block ON reporting_alerts (block_id, cra) WHERE closed_at IS NULL
    AND block_id IS NOT NULL;
