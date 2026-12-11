-- R-63 direct-dispute intake and R-66 cross-channel duplicate match (roadmap-2026-12.md §4c). Synthetic only.
-- Every write to these tables is also an audit event in the same transaction (CROSS_CHANNEL_LINKED,
-- FOLLOW_UP_LINKED, CORRESPONDENCE_RECEIVED, CORRESPONDENCE_OPENED, DUE_DATE_EXTENDED); the tables are the index.

-- How a DIRECT letter reached us (mail scan, upload or email). NULL on ACDV cases.
ALTER TABLE cases ADD COLUMN intake_route text
    CHECK (intake_route IS NULL OR intake_route IN ('MAIL_SCAN', 'UPLOAD', 'EMAIL'));
CREATE INDEX cases_channel_idx ON cases (tenant_id, channel);

-- R-66 item 3: two cases linked as the same dispute through different channels (CROSS_CHANNEL), or a direct
-- follow-up that arrived after the earlier case closed (FOLLOW_UP_AFTER_CLOSE, PM ruling 2026-12-08 (2)).
-- Stored once per pair (case_id = the later intake); read in both directions. Insert-only.
CREATE TABLE case_links (
    link_id         bigserial PRIMARY KEY,
    tenant_id       text NOT NULL REFERENCES tenants(tenant_id),
    case_id         text NOT NULL REFERENCES cases(case_id),
    linked_case_id  text NOT NULL REFERENCES cases(case_id),
    kind            text NOT NULL CHECK (kind IN ('CROSS_CHANNEL', 'FOLLOW_UP_AFTER_CLOSE')),
    rule_id         text NOT NULL,
    rule_version    text NOT NULL,
    basis           jsonb NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK (case_id <> linked_case_id),
    UNIQUE (tenant_id, case_id, linked_case_id, kind)
);
CREATE INDEX case_links_other ON case_links (tenant_id, linked_case_id);
CREATE TRIGGER case_links_insert_only
    BEFORE UPDATE OR DELETE ON case_links
    FOR EACH ROW EXECUTE FUNCTION platform_reject_mutation();
CREATE TRIGGER case_links_no_truncate
    BEFORE TRUNCATE ON case_links
    FOR EACH STATEMENT EXECUTE FUNCTION platform_reject_mutation();

-- PM ruling 2026-12-08 (2): a consumer follow-up that arrives before the case closes is attached to the open
-- case as correspondence. The letter text is kept here (synthetic); the case's own attachments are unchanged.
-- Only the first opening by a reviewer may be written afterwards (opened_by / opened_at, once).
CREATE TABLE case_correspondence (
    corr_id             bigserial PRIMARY KEY,
    tenant_id           text NOT NULL REFERENCES tenants(tenant_id),
    case_id             text NOT NULL REFERENCES cases(case_id),
    letter_reference    text,
    intake_route        text CHECK (intake_route IS NULL OR intake_route IN ('MAIL_SCAN', 'UPLOAD', 'EMAIL')),
    date_received       date NOT NULL,
    raw_payload_sha256  text NOT NULL,
    attachments         jsonb NOT NULL DEFAULT '[]',
    portal_text         text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    opened_by           text,
    opened_role         text,
    opened_at           timestamptz,
    CHECK ((opened_by IS NULL) = (opened_at IS NULL))
);
CREATE INDEX case_correspondence_case ON case_correspondence (tenant_id, case_id);
CREATE UNIQUE INDEX case_correspondence_payload_uq ON case_correspondence (tenant_id, case_id, raw_payload_sha256);

CREATE OR REPLACE FUNCTION case_correspondence_open_once() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'UPDATE' OR OLD.opened_at IS NOT NULL
       OR (NEW.corr_id, NEW.tenant_id, NEW.case_id, NEW.letter_reference, NEW.intake_route, NEW.date_received,
           NEW.raw_payload_sha256, NEW.attachments, NEW.portal_text, NEW.created_at)
          IS DISTINCT FROM
          (OLD.corr_id, OLD.tenant_id, OLD.case_id, OLD.letter_reference, OLD.intake_route, OLD.date_received,
           OLD.raw_payload_sha256, OLD.attachments, OLD.portal_text, OLD.created_at) THEN
        RAISE EXCEPTION 'case_correspondence: only the first opening may be recorded (%)', TG_OP
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER case_correspondence_guard
    BEFORE UPDATE OR DELETE ON case_correspondence
    FOR EACH ROW EXECUTE FUNCTION case_correspondence_open_once();
CREATE TRIGGER case_correspondence_no_truncate
    BEFORE TRUNCATE ON case_correspondence
    FOR EACH STATEMENT EXECUTE FUNCTION platform_reject_mutation();

-- R-63 item 2: the conditional extension, recorded only by a person, at most once per case. Insert-only.
CREATE TABLE due_date_extensions (
    tenant_id       text NOT NULL REFERENCES tenants(tenant_id),
    case_id         text NOT NULL REFERENCES cases(case_id) UNIQUE,
    corr_id         bigint NOT NULL REFERENCES case_correspondence(corr_id),
    old_due_date    date NOT NULL,
    new_due_date    date NOT NULL CHECK (new_due_date > old_due_date),
    reason          text NOT NULL CHECK (length(btrim(reason)) >= 10),
    rule            jsonb NOT NULL,
    recorded_by     text NOT NULL,
    recorded_role   text NOT NULL,
    recorded_at     timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER due_date_extensions_insert_only
    BEFORE UPDATE OR DELETE ON due_date_extensions
    FOR EACH ROW EXECUTE FUNCTION platform_reject_mutation();
