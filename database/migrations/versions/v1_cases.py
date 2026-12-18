"""律所、账号、案件及成员关系。"""

from alembic import op

revision = "v1_cases"
down_revision = None


def upgrade():
    op.execute("""
    CREATE TABLE firm (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text UNIQUE NOT NULL,
        active boolean NOT NULL DEFAULT true
    );
    CREATE TABLE account (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), login_key text UNIQUE NOT NULL,
        display_name text NOT NULL, active boolean NOT NULL DEFAULT true,
        session_epoch int NOT NULL DEFAULT 1
    );
    CREATE TABLE firm_member (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), firm_id uuid NOT NULL REFERENCES firm,
        account_id uuid NOT NULL REFERENCES account, role text NOT NULL,
        can_lead boolean NOT NULL DEFAULT false, active boolean NOT NULL DEFAULT true,
        UNIQUE (firm_id, account_id), UNIQUE (firm_id, id)
    );
    CREATE TABLE case_file (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), firm_id uuid NOT NULL REFERENCES firm,
        case_no text NOT NULL, title text NOT NULL, case_type text NOT NULL,
        stage text NOT NULL, status text NOT NULL, lead_id uuid NOT NULL,
        cause text, represented_party text, revision integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (firm_id, case_no), UNIQUE (firm_id, id),
        FOREIGN KEY (firm_id, lead_id) REFERENCES firm_member(firm_id, id)
    );
    CREATE TABLE case_member (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), firm_id uuid NOT NULL,
        case_id uuid NOT NULL, membership_id uuid NOT NULL,
        is_lead boolean NOT NULL DEFAULT false, active boolean NOT NULL DEFAULT true,
        FOREIGN KEY (firm_id, case_id) REFERENCES case_file(firm_id, id),
        FOREIGN KEY (firm_id, membership_id) REFERENCES firm_member(firm_id, id)
    );
    CREATE UNIQUE INDEX one_lead ON case_member(case_id) WHERE active AND is_lead;
    CREATE UNIQUE INDEX one_access ON case_member(membership_id, case_id) WHERE active;
    CREATE FUNCTION check_lead() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM case_file c
            JOIN case_member m ON m.case_id=c.id AND m.active
            JOIN firm_member f ON f.id=m.membership_id
            WHERE (m.is_lead <> (m.membership_id=c.lead_id))
                OR (m.is_lead AND NOT f.can_lead)
        ) THEN RAISE EXCEPTION '主办资格或关联不一致' USING ERRCODE='23514';
        END IF;
        RETURN NULL;
    END $$;
    """)
    for table in ("case_member", "case_file", "firm_member"):
        op.execute(f"""CREATE CONSTRAINT TRIGGER consistent_lead
          AFTER INSERT OR UPDATE ON {table} DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW EXECUTE FUNCTION check_lead()""")


def downgrade():
    op.execute("DROP TABLE case_member, case_file, firm_member, account, firm")
    op.execute("DROP FUNCTION check_lead()")
