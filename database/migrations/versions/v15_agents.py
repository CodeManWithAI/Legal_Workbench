"""V0.6-3 智能体编排，仅可在隔离演练库安装。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v15_agents"
down_revision = "v14_legal"


def _isolated():
    if not op.get_bind().engine.url.database.startswith("caseaxis_test_"):
        raise ValueError("智能体演练只允许隔离测试库")


def upgrade():
    _isolated()
    op.execute("""DO $$ BEGIN IF to_regclass('public.mining_run') IS NOT NULL
       THEN RAISE EXCEPTION '挖掘库不能安装演练结构'; END IF; END $$""")
    op.execute(
        "CREATE SCHEMA IF NOT EXISTS agent_checkpoint AUTHORIZATION caseaxis_app"
    )
    table(
        "agent_flow",
        """run_id uuid NOT NULL UNIQUE, pack_id uuid NOT NULL UNIQUE,
        thread_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(), graph_version text NOT NULL,
        plan jsonb NOT NULL, phase text NOT NULL DEFAULT 'INITIAL',
        seq int NOT NULL DEFAULT 0, deadline timestamptz NOT NULL,
        targets jsonb NOT NULL DEFAULT '[]', decision text CHECK(decision IN ('approve','skip')),
        batch_id uuid UNIQUE, generation int NOT NULL DEFAULT 0,
        CHECK(batch_id IS NULL OR decision='approve')""",
        {"run_id": "ai_run", "pack_id": "retrieval_pack"},
        "phase,seq,deadline,targets,decision,batch_id,generation",
    )
    op.execute("""
    CREATE TABLE agent_branch (
        run_id uuid NOT NULL REFERENCES agent_flow(run_id),
        unit_id uuid PRIMARY KEY, skill text NOT NULL, phase text NOT NULL,
        packet jsonb NOT NULL, finding jsonb, quality text NOT NULL DEFAULT 'PENDING',
        UNIQUE(run_id,phase,skill), UNIQUE(run_id,unit_id),
        FOREIGN KEY(run_id,unit_id) REFERENCES work_unit(run_id,id)
    );
    CREATE TABLE agent_event (
        run_id uuid NOT NULL REFERENCES agent_flow(run_id), seq int NOT NULL,
        event text NOT NULL, details jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(run_id,seq)
    );
    ALTER TABLE ai_run ADD CONSTRAINT agent_actor UNIQUE(id,member_id);
    CREATE TABLE agent_review (
        run_id uuid NOT NULL, unit_id uuid NOT NULL, revision int NOT NULL,
        member_id uuid NOT NULL, decision text NOT NULL, reason text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(unit_id,revision),
        FOREIGN KEY(run_id,unit_id) REFERENCES agent_branch(run_id,unit_id),
        FOREIGN KEY(run_id,member_id) REFERENCES ai_run(id,member_id)
    );
    GRANT SELECT,INSERT ON agent_branch,agent_event,agent_review TO caseaxis_app;
    GRANT UPDATE(finding,quality) ON agent_branch TO caseaxis_app;
    """)


def downgrade():
    _isolated()
    op.execute("""
        DROP TABLE agent_review,agent_event,agent_branch,agent_flow;
        ALTER TABLE ai_run DROP CONSTRAINT agent_actor;
    """)
