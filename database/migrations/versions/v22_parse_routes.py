"""原有批次保持本地。每个外发工作单元最多取得一次发送权。"""

from alembic import op

revision = "v22_parse_routes"
down_revision = "v21_cause_packs"


def upgrade():
    op.execute("""
    ALTER TABLE parse_batch DROP CONSTRAINT parse_batch_local_only_check;
    CREATE TABLE parse_dispatch (
        unit_id uuid PRIMARY KEY REFERENCES work_unit(id),
        provider text NOT NULL CHECK(provider IN ('mineru','omni')),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp()
    );
    GRANT SELECT,INSERT ON parse_dispatch TO caseaxis_app;
    """)


def downgrade():
    if not op.get_bind().engine.url.database.startswith("caseaxis_test_"):
        raise ValueError("只允许回退隔离测试库")
    op.execute("""DROP TABLE parse_dispatch;
        ALTER TABLE parse_batch ADD CONSTRAINT parse_batch_local_only_check CHECK(local_only) NOT VALID""")
