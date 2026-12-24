"""律所规则事件和案由适用快照均只追加。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v21_cause_packs"
down_revision = "v20_strategy"


def upgrade():
    op.execute("""
    DO $$ BEGIN IF to_regclass('public.agent_flow') IS NOT NULL
        THEN RAISE EXCEPTION '演练库不能安装案由规则'; END IF; END $$;
    CREATE TABLE rule_pack_event(
        firm_id uuid NOT NULL, pack_id uuid NOT NULL, revision integer NOT NULL CHECK(revision>0),
        actor_id uuid NOT NULL, write_key uuid NOT NULL, body_digest text NOT NULL,
        action text NOT NULL CHECK(action IN ('save','submit','approve','return','publish','disable','enable')),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(), payload jsonb NOT NULL,
        PRIMARY KEY(firm_id,pack_id,revision), UNIQUE(firm_id,actor_id,write_key),
        FOREIGN KEY(firm_id,actor_id) REFERENCES firm_member(firm_id,id)
    );
    GRANT SELECT,INSERT ON rule_pack_event TO caseaxis_app;
    """)
    table(
        "case_rule_profile",
        """actor_id uuid NOT NULL, payload jsonb NOT NULL,
        FOREIGN KEY(firm_id,actor_id) REFERENCES firm_member(firm_id,id),
        UNIQUE(firm_id,case_id,revision)""",
    )


def downgrade():
    if not op.get_bind().engine.url.database.startswith("caseaxis_test_"):
        raise ValueError("只允许回退隔离测试库")
    op.execute("DROP TABLE case_rule_profile,rule_pack_event")
