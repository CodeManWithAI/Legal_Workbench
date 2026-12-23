"""V0.6-5 日常挖掘从 v14 独立升级，不经过 v15 演练库。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v16_mining"
down_revision = "v14_legal"


def upgrade():
    op.execute("""DO $$ BEGIN IF to_regclass('public.agent_flow') IS NOT NULL
       THEN RAISE EXCEPTION '演练库不能启用真实挖掘'; END IF; END $$""")
    table(
        "mining_run",
        """owner_id uuid NOT NULL, version text NOT NULL, question text NOT NULL,
        mode text NOT NULL CHECK(mode IN ('rules','bge')), omitted integer NOT NULL,
        source_ids jsonb NOT NULL, state text NOT NULL DEFAULT 'RUNNING'
        CHECK(state IN ('RUNNING','WAITING','REVIEW','CANCELLED','STALE')),
        suggestions jsonb NOT NULL DEFAULT '[]', decision text CHECK(decision IN ('approve','skip')),
        batch_id uuid UNIQUE, deadline timestamptz NOT NULL DEFAULT now()+interval '5 minutes',
        CHECK((batch_id IS NOT NULL) = (decision IS NOT DISTINCT FROM 'approve'))""",
        {"owner_id": "case_member"},
        "revision,state,suggestions,decision,batch_id,deadline",
    )
    table(
        "mining_branch",
        """run_id uuid NOT NULL, skill text NOT NULL, phase text NOT NULL,
        status text NOT NULL DEFAULT 'QUEUED' CHECK(status IN
        ('QUEUED','RUNNING','FOUND','NO_HIT','PARTIAL','UNCOVERED','CANCELLED')),
        CHECK((phase='INITIAL' AND skill IN ('C03','C04','C05','C06','C10','C11'))
            OR (phase='SPECIAL' AND skill IN ('C06','C10'))),
        started_at timestamptz, lease uuid, lease_until timestamptz,
        attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 2),
        finished_at timestamptz, result jsonb, UNIQUE(run_id,phase,skill)""",
        {"run_id": "mining_run"},
        "status,started_at,lease,lease_until,attempts,finished_at,result",
    )
    table(
        "mining_review",
        """branch_id uuid NOT NULL, owner_id uuid NOT NULL, position int NOT NULL CHECK(position>=0),
        decision text NOT NULL CHECK(decision IN ('采纳','驳回','退回')), reason text NOT NULL,
        UNIQUE(branch_id,position,revision)""",
        {"branch_id": "mining_branch", "owner_id": "case_member"},
    )
    op.execute("""
        CREATE INDEX mining_history ON mining_run(case_id,owner_id,created_at DESC);
        CREATE UNIQUE INDEX mining_active ON mining_run(case_id,owner_id)
          WHERE state IN ('RUNNING','WAITING');
        CREATE INDEX mining_queue ON mining_branch(created_at) WHERE status IN ('QUEUED','RUNNING');
    """)


def downgrade():
    if not op.get_bind().engine.url.database.startswith("caseaxis_test_"):
        raise ValueError("只允许回退隔离测试库")
    op.execute("DROP TABLE mining_review,mining_branch,mining_run")
