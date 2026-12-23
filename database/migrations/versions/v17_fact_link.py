"""已采纳的挖掘发现与账本候选一一对应。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v17_fact_link"
down_revision = "v16_mining"


def upgrade():
    op.execute("""ALTER TABLE mining_review
        ADD CONSTRAINT mining_review_identity UNIQUE(id,branch_id,position)""")
    table(
        "mining_fact_link",
        """review_id uuid NOT NULL UNIQUE, branch_id uuid NOT NULL,
        position int NOT NULL CHECK(position>=0), prop_id uuid NOT NULL UNIQUE,
        fact_id uuid NOT NULL UNIQUE, UNIQUE(branch_id,position),
        FOREIGN KEY(prop_id,fact_id) REFERENCES fact_version(prop_id,id),
        FOREIGN KEY(review_id,branch_id,position)
            REFERENCES mining_review(id,branch_id,position)""",
        {
            "review_id": "mining_review",
            "prop_id": "proposition",
            "fact_id": "fact_version",
        },
    )


def downgrade():
    if not op.get_bind().engine.url.database.startswith("caseaxis_test_"):
        raise ValueError("只允许回退隔离测试库")
    op.execute("DROP TABLE mining_fact_link")
    op.execute("ALTER TABLE mining_review DROP CONSTRAINT mining_review_identity")
