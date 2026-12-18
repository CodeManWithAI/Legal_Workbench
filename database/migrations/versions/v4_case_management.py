"""案件资料、成员历史和内部编号。"""

from alembic import op

revision = "v4_case_management"
down_revision = "v3_password"


def upgrade():
    op.execute("""
    CREATE SEQUENCE case_number;
    SELECT setval('case_number', COALESCE(MAX(substring(case_no from '[0-9]+$')::bigint),0)+1,false)
      FROM case_file WHERE case_no ~ '^CA-[0-9]{4}-[0-9]+$';
    ALTER TABLE case_file ADD COLUMN goal text, ADD COLUMN updated_at timestamptz;
    SET CONSTRAINTS ALL IMMEDIATE;
    UPDATE case_file SET updated_at=created_at;
    ALTER TABLE case_file ALTER updated_at SET NOT NULL, ALTER updated_at SET DEFAULT now();
    ALTER TABLE case_member ADD COLUMN case_role text,
      ADD COLUMN joined_at timestamptz, ADD COLUMN ended_at timestamptz,
      ADD CONSTRAINT case_membership_ref UNIQUE(firm_id,case_id,id);
    UPDATE case_member m SET case_role=CASE WHEN m.is_lead THEN 'lead'
      WHEN f.role='律师助理' THEN 'assistant'
      WHEN f.can_lead OR f.role='协办律师' THEN 'counsel' END
      FROM firm_member f WHERE f.id=m.membership_id;
    ALTER TABLE case_member ALTER case_role SET NOT NULL, ALTER joined_at SET DEFAULT now(),
      ADD CONSTRAINT case_role_check CHECK(case_role IN ('lead','counsel','assistant')
        AND (case_role='lead')=is_lead);
    GRANT USAGE ON SEQUENCE case_number TO caseaxis_app;
    GRANT INSERT ON case_file,case_member TO caseaxis_app;
    GRANT UPDATE(title,case_type,stage,lead_id,cause,represented_party,goal,revision,updated_at)
      ON case_file TO caseaxis_app;
    GRANT UPDATE(active,ended_at) ON case_member TO caseaxis_app;
    """)
    grants_and_history()


def downgrade():
    drop_history()
    op.execute("""
    REVOKE INSERT ON case_file,case_member FROM caseaxis_app;
    REVOKE UPDATE(title,case_type,stage,lead_id,cause,represented_party,goal,revision,updated_at)
      ON case_file FROM caseaxis_app;
    REVOKE UPDATE(active,ended_at) ON case_member FROM caseaxis_app;
    ALTER TABLE case_member DROP CONSTRAINT case_membership_ref,
      DROP COLUMN case_role,DROP COLUMN joined_at,DROP COLUMN ended_at;
    ALTER TABLE case_file DROP COLUMN goal,DROP COLUMN updated_at;
    DROP SEQUENCE case_number;
    """)


def grants_and_history():
    op.execute("""
    CREATE TABLE case_audit (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      firm_id uuid NOT NULL REFERENCES firm, case_id uuid,
      actor_account_id uuid NOT NULL REFERENCES account, actor_member_id uuid NOT NULL,
      actor_role text NOT NULL, action text NOT NULL, object_kind text NOT NULL, object_id uuid,
      request_id uuid NOT NULL, outcome text NOT NULL CHECK(outcome IN ('ok','deny')),
      reason_code text, occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      details jsonb NOT NULL DEFAULT '{}', write_key uuid, target_key text, body_digest text, result_ref jsonb,
      UNIQUE (firm_id,case_id,id),
      FOREIGN KEY (firm_id,case_id) REFERENCES case_file(firm_id,id),
      FOREIGN KEY (firm_id,actor_member_id) REFERENCES firm_member(firm_id,id)
    );
    CREATE INDEX event_order ON case_audit(firm_id,case_id,occurred_at DESC,id DESC);
    CREATE INDEX event_actor ON case_audit(firm_id,case_id,actor_account_id,occurred_at DESC,id DESC);
    CREATE UNIQUE INDEX write_receipt ON case_audit(firm_id,actor_account_id,action,target_key,write_key)
      WHERE outcome='ok';
    CREATE TABLE case_grant (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      firm_id uuid NOT NULL, case_id uuid NOT NULL, grantor_id uuid NOT NULL, grantee_id uuid NOT NULL,
      action text NOT NULL CHECK(action='upload'),scope_kind text NOT NULL CHECK(scope_kind='case'),
      valid_from timestamptz NOT NULL, valid_until timestamptz NOT NULL,
      state text NOT NULL CHECK(state IN ('active','paused','confirmed','revoked','expired')),
      revoked_at timestamptz, revoke_reason text, paused_by uuid, prior_grant_id uuid UNIQUE,
      revision integer NOT NULL DEFAULT 1,
      CHECK(valid_until>valid_from AND grantor_id<>grantee_id),
      CHECK(state<>'paused' OR paused_by IS NOT NULL),
      UNIQUE(firm_id,case_id,id),
      FOREIGN KEY(firm_id,case_id,grantor_id) REFERENCES case_member(firm_id,case_id,id),
      FOREIGN KEY(firm_id,case_id,grantee_id) REFERENCES case_member(firm_id,case_id,id),
      FOREIGN KEY(firm_id,case_id,prior_grant_id) REFERENCES case_grant(firm_id,case_id,id),
      FOREIGN KEY(firm_id,case_id,paused_by) REFERENCES case_audit(firm_id,case_id,id)
        DEFERRABLE INITIALLY DEFERRED
    );
    CREATE UNIQUE INDEX one_pending ON case_grant(grantee_id,action) WHERE state IN ('active','paused');
    CREATE INDEX grant_lookup ON case_grant(firm_id,case_id,grantee_id,action,valid_until);
    GRANT INSERT ON case_grant,case_audit TO caseaxis_app;
    GRANT UPDATE(state,revoked_at,revoke_reason,paused_by,revision) ON case_grant TO caseaxis_app;
    """)


def drop_history():
    op.execute("DROP TABLE case_grant,case_audit")
