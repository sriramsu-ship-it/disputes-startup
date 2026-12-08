-- Demo module (range 0020-0029). PRD v1.3 R-50 "try your own letter" (level1-demo-brief.md §6).
-- letter_tool_enabled: the per-sandbox ADMIN switch, off by default (changes are audited).
-- sandbox_letters: one row per ACCEPTED letter (limits and the in-flight check). Rejected letters are never
-- stored: only an audit event with pattern classes and counts. The accepted text itself lives in the case
-- (its attachment), like any dispute; this table keeps only its length and hash.
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS letter_tool_enabled boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS sandbox_letters (
    letter_id      bigserial PRIMARY KEY,
    tenant_id      text NOT NULL REFERENCES tenants(tenant_id),
    submitted_by   text NOT NULL,
    submitted_role text NOT NULL,
    scenario       text NOT NULL CHECK (scenario IN ('CLEAN', 'LATE_LEDGER_ON_TIME', 'LATE_LEDGER_AGREES', 'LATE_FORBEARANCE')),
    chars          integer NOT NULL,
    text_sha256    text NOT NULL,
    status         text NOT NULL CHECK (status IN ('PROCESSING', 'DONE', 'FAILED')),
    case_id        text REFERENCES cases(case_id),
    error          text,
    submitted_at   timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz
);
CREATE INDEX IF NOT EXISTS sandbox_letters_tenant_day ON sandbox_letters (tenant_id, submitted_at);
