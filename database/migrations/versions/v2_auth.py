"""受保护的认证字段及追加式审计。"""

from alembic import op

revision = "v2_auth"
down_revision = "v1_cases"


def upgrade():
    op.execute("""
    CREATE TABLE credential (
        account_id uuid PRIMARY KEY REFERENCES account,
        password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
        secret_enc bytea NOT NULL, key_version int NOT NULL DEFAULT 1,
        bound boolean NOT NULL DEFAULT false, last_step bigint NOT NULL DEFAULT -1,
        failures int NOT NULL DEFAULT 0 CHECK (failures BETWEEN 0 AND 5),
        locked_until timestamptz, version int NOT NULL DEFAULT 1
    );
    CREATE TABLE identity_audit (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), request_id uuid NOT NULL,
        happened_at timestamptz NOT NULL DEFAULT now(),
        account_id uuid REFERENCES account, membership_id uuid REFERENCES firm_member,
        event text NOT NULL, result text NOT NULL, reason text NOT NULL
    );
    CREATE INDEX audit_request ON identity_audit(request_id);
    GRANT INSERT ON identity_audit TO caseaxis_app;
    GRANT UPDATE(last_step, failures, locked_until) ON credential TO caseaxis_app;
    """)


def downgrade():
    op.execute("DROP TABLE identity_audit, credential")
