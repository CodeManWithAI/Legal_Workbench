"""授权、任务、原文引用按案隔离。迁移本身不授权、不补跑。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v12_semantic"
down_revision = "v11_parsing"


def upgrade():
    table(
        "semantic_policy",
        """member_id uuid NOT NULL, enabled boolean NOT NULL,
        case_limit numeric(16,2) NOT NULL CHECK(case_limit>0),
        item_limit numeric(16,2) NOT NULL CHECK(item_limit>0),
        revoked_at timestamptz, UNIQUE(case_id,revision)""",
        {"member_id": "case_member"},
        "revoked_at",
    )
    op.execute("""
        CREATE UNIQUE INDEX semantic_active ON semantic_policy(case_id) WHERE revoked_at IS NULL;
        ALTER TABLE parse_input ADD CONSTRAINT semantic_source
          UNIQUE(firm_id,case_id,run_id,item_id,file_version_id);
    """)
    table(
        "semantic_job",
        """policy_id uuid NOT NULL, run_id uuid NOT NULL,
        item_id uuid NOT NULL, file_version_id uuid NOT NULL,
        input_digest text NOT NULL CHECK(input_digest ~ '^[0-9a-f]{64}$'),
        reservation_key uuid UNIQUE NOT NULL,
        usage jsonb, elapsed_ms integer CHECK(elapsed_ms>=0), model text, tariff text,
        state text NOT NULL CHECK(state IN ('RESERVED','PENDING','SETTLED','RELEASED')),
        reserved numeric(20,6) NOT NULL CHECK(reserved>0),
        settled numeric(20,6) NOT NULL DEFAULT 0 CHECK(settled>=0 AND settled<=reserved),
        UNIQUE(case_id,item_id,input_digest),
        FOREIGN KEY(firm_id,case_id,run_id,item_id,file_version_id)
          REFERENCES parse_input(firm_id,case_id,run_id,item_id,file_version_id)""",
        {"policy_id": "semantic_policy"},
        "state,settled,usage,elapsed_ms,model,tariff",
    )
    table(
        "semantic_candidate",
        """job_id uuid NOT NULL, source_id uuid NOT NULL,
        category text NOT NULL, model text NOT NULL, coverage text NOT NULL,
        candidate jsonb NOT NULL""",
        {"job_id": "semantic_job", "source_id": "content_unit_version"},
    )


def downgrade():
    op.execute("""
        DROP TABLE semantic_candidate, semantic_job, semantic_policy;
        ALTER TABLE parse_input DROP CONSTRAINT semantic_source;
    """)
