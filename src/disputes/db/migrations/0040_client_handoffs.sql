-- R-42 client handoff (PRD v1.3 §6.1 Q14): a case attribute, not a state. One open handoff per case;
-- the history of closed ones is kept. Every open and close is also an audit event (CLIENT_HANDOFF_OPENED /
-- CLIENT_HANDOFF_CLOSED), so the chain is the record; this table is the queryable index.
CREATE TABLE client_handoffs (
    handoff_id    bigserial PRIMARY KEY,
    tenant_id     text NOT NULL REFERENCES tenants(tenant_id),
    case_id       text NOT NULL,
    reason        text NOT NULL CHECK (reason IN ('ID_FRAUD_SUSPECTED', 'CLIENT_RECORDS_NEEDED', 'DELETE_PREAPPROVAL',
                                                  'POLICY_DECISION', 'LEGAL_OR_REGULATOR', 'OTHER')),
    reason_text   text,
    cra_due_date  date,
    opened_at     timestamptz NOT NULL DEFAULT now(),
    opened_by     text NOT NULL,
    opened_role   text,
    closed_at     timestamptz,
    closed_by     text,
    close_note    text,
    close_result  text CHECK (close_result IN ('CONTINUE', 'OUT_OF_SCOPE')),
    FOREIGN KEY (case_id) REFERENCES cases(case_id),
    CHECK (reason <> 'OTHER' OR length(btrim(coalesce(reason_text, ''))) >= 10),
    CHECK ((closed_at IS NULL) = (close_result IS NULL))
);
CREATE UNIQUE INDEX client_handoffs_one_open ON client_handoffs (tenant_id, case_id) WHERE closed_at IS NULL;
CREATE INDEX client_handoffs_tenant_open ON client_handoffs (tenant_id) WHERE closed_at IS NULL;
