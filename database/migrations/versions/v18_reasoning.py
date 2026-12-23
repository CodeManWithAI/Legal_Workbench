"""本案要件及不可变审核历史。引用均由同案外键约束。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v18_reasoning"
down_revision = "v17_fact_link"


def upgrade():
    table(
        "reasoning_element",
        "owner_id uuid NOT NULL",
        {"owner_id": "case_member"},
    )
    table(
        "reasoning_version",
        """element_id uuid NOT NULL, author_id uuid NOT NULL,
        state text NOT NULL CHECK(state IN ('DRAFT','CONFIRMED','REJECTED')),
        payload jsonb NOT NULL, decision_reason text NOT NULL,
        task_id uuid UNIQUE, snapshot text NOT NULL,
        CHECK(revision > 0), UNIQUE(element_id,revision),
        CHECK((state='DRAFT')=(decision_reason=''))""",
        {
            "element_id": "reasoning_element",
            "author_id": "case_member",
            "task_id": "case_task",
        },
    )
    table(
        "reasoning_basis",
        """version_id uuid NOT NULL, fact_id uuid, unit_id uuid, citation_id uuid,
        side text CHECK(side IN ('support','counter')),
        CHECK(num_nonnulls(fact_id,unit_id,citation_id)=1),
        CHECK((unit_id IS NULL)=(side IS NULL)),
        UNIQUE(version_id,fact_id), UNIQUE(version_id,unit_id), UNIQUE(version_id,citation_id)""",
        {
            "version_id": "reasoning_version",
            "fact_id": "fact_version",
            "unit_id": "content_unit_version",
            "citation_id": "legal_citation",
        },
    )


def downgrade():
    if not op.get_bind().engine.url.database.startswith("caseaxis_test_"):
        raise ValueError("只允许回退隔离测试库")
    op.execute("DROP TABLE reasoning_basis,reasoning_version,reasoning_element")
