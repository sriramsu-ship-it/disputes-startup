-- Demo module (range 0020-0029). PRD v1.3 R-49 / R-50 / R-48 (local part).
-- case_labels: a demo label on a case ("Guided" for the R-49 pack, "Your letter" for R-50), with a
-- one-line plain-English description. Display metadata only: it never feeds rules or outcomes.
CREATE TABLE IF NOT EXISTS case_labels (
    case_id      text PRIMARY KEY REFERENCES cases(case_id),
    tenant_id    text NOT NULL REFERENCES tenants(tenant_id),
    label        text NOT NULL CHECK (label IN ('Guided', 'Your letter')),
    label_key    text,                 -- e.g. G1..G8, G7-PRIOR
    title        text NOT NULL,
    description  text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS case_labels_tenant_idx ON case_labels (tenant_id, label);

-- R-48: a sandbox tenant is marked at creation. Locally the seed marks the demo tenant so R-50's
-- gate is the same rule as hosted.
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS is_sandbox boolean NOT NULL DEFAULT false;
