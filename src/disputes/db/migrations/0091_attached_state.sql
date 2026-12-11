-- PM ruling 2026-12-11 (R-63 follow-up): a confirmed attach closes the follow-up case in the terminal state ATTACHED,
-- linked to the case it joined. Synthetic only. The move is a state_machine.transition (STATE_CHANGED audit event)
-- in the same transaction as ATTACH_CONFIRMED on both case chains (direct_cases.confirm_attach).
-- attached_to_case_id is written once, in that transaction, and only together with state = 'ATTACHED'.
ALTER TABLE cases ADD COLUMN attached_to_case_id text REFERENCES cases(case_id);
ALTER TABLE cases ADD CONSTRAINT cases_attached_link_chk
    CHECK ((state = 'ATTACHED') = (attached_to_case_id IS NOT NULL) AND attached_to_case_id IS DISTINCT FROM case_id);
CREATE INDEX cases_attached_to_idx ON cases (tenant_id, attached_to_case_id) WHERE attached_to_case_id IS NOT NULL;
