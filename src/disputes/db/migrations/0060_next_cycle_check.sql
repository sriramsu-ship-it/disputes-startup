-- R-57 next-cycle consistency check. cycle_checks: one row per (tenant, file hash), so a re-run of the same
-- file is recognised (AC-57.3). reporting_alerts: one open re-reporting alert per correction at most; it is a
-- queue row, not a case state, and closes only when a later check confirms the correction. Notes are the
-- supervisor's Acknowledge and Raise-with-client entries. Every change is also an audit event.
CREATE TABLE cycle_checks (
    check_id     bigserial PRIMARY KEY,
    tenant_id    text NOT NULL REFERENCES tenants(tenant_id),
    file_sha256  text NOT NULL,
    cycle        text NOT NULL,
    file_date    date NOT NULL,
    checked_at   timestamptz NOT NULL DEFAULT now(),
    checked_by   text NOT NULL,
    summary      jsonb NOT NULL,
    rechecks     integer NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, file_sha256)
);
CREATE TABLE reporting_alerts (
    alert_id       bigserial PRIMARY KEY,
    tenant_id      text NOT NULL REFERENCES tenants(tenant_id),
    case_id        text NOT NULL REFERENCES cases(case_id),
    correction_id  text NOT NULL REFERENCES cra_corrections(correction_id),
    cra            text NOT NULL,
    account_number text NOT NULL,
    kind           text NOT NULL CHECK (kind IN ('REVERTED', 'MISSING', 'REAPPEARED')),
    field          text NOT NULL,
    month          text,
    expected       text NOT NULL,
    found          text NOT NULL,
    file_sha256    text NOT NULL,
    file_date      date NOT NULL,
    opened_at      timestamptz NOT NULL DEFAULT now(),
    rechecked_at   timestamptz,
    closed_at      timestamptz,
    closed_file_date date,
    raised_at      timestamptz,
    raised_by      text,
    raised_text    text
);
CREATE UNIQUE INDEX reporting_alerts_one_open ON reporting_alerts (correction_id) WHERE closed_at IS NULL;
CREATE INDEX reporting_alerts_tenant_open ON reporting_alerts (tenant_id) WHERE closed_at IS NULL;
CREATE TABLE reporting_alert_notes (
    note_id    bigserial PRIMARY KEY,
    alert_id   bigint NOT NULL REFERENCES reporting_alerts(alert_id),
    tenant_id  text NOT NULL REFERENCES tenants(tenant_id),
    kind       text NOT NULL CHECK (kind IN ('ACKNOWLEDGE', 'RAISE_WITH_CLIENT')),
    text       text NOT NULL CHECK (length(btrim(text)) >= 10),
    by_user    text NOT NULL,
    by_role    text NOT NULL,
    at         timestamptz NOT NULL DEFAULT now()
);
