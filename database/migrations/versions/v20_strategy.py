"""按主办任期保存同一争点的策略版本、来源和决定。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v20_strategy"
down_revision = "v19_argument_review"


def upgrade():
    op.execute("""
    DO $$ BEGIN IF to_regclass('public.agent_flow') IS NOT NULL
        THEN RAISE EXCEPTION '演练库不能安装策略比较'; END IF; END $$;
    """)
    table(
        "strategy_comparison",
        """owner_id uuid NOT NULL, issue_key uuid NOT NULL, subject_digest text NOT NULL,
        UNIQUE(owner_id,issue_key,subject_digest), UNIQUE(id,owner_id,issue_key),
        UNIQUE(id,owner_id)""",
        {"owner_id": "case_member"},
    )
    table(
        "strategy_version",
        """comparison_id uuid NOT NULL, owner_id uuid NOT NULL, issue_key uuid NOT NULL,
        run_id uuid NOT NULL, snapshot_id uuid NOT NULL, review_set uuid NOT NULL,
        purpose text NOT NULL DEFAULT 'ARGUMENT' CHECK(purpose='ARGUMENT'),
        argument_decision_id uuid NOT NULL, content_digest text NOT NULL, basis_digest text NOT NULL,
        previous_id uuid, payload jsonb NOT NULL, CHECK (revision>0 AND id<>previous_id),
        CHECK ((revision=1)=(previous_id IS NULL)), UNIQUE(comparison_id,revision),
        UNIQUE(comparison_id,id), UNIQUE(id,snapshot_id), UNIQUE(previous_id),
        FOREIGN KEY(comparison_id,owner_id,issue_key)
            REFERENCES strategy_comparison(id,owner_id,issue_key),
        FOREIGN KEY(run_id,owner_id,issue_key,purpose)
            REFERENCES argument_run(id,owner_id,issue_key,purpose),
        FOREIGN KEY(run_id,snapshot_id) REFERENCES argument_run(id,snapshot_id),
        FOREIGN KEY(run_id,argument_decision_id) REFERENCES argument_decision(run_id,id),
        FOREIGN KEY(run_id,review_set,content_digest)
            REFERENCES argument_decision(run_id,review_set,content_digest),
        FOREIGN KEY(comparison_id,previous_id) REFERENCES strategy_version(comparison_id,id)""",
        {"comparison_id": "strategy_comparison", "run_id": "argument_run"},
    )
    op.execute("CREATE INDEX ON strategy_version(run_id,revision DESC)")
    table(
        "strategy_reference",
        """version_id uuid NOT NULL, snapshot_id uuid NOT NULL, source_id uuid NOT NULL,
        path_key text NOT NULL, relation text NOT NULL CHECK(relation IN ('support','counter')),
        UNIQUE(version_id,path_key,source_id,relation),
        FOREIGN KEY(version_id,snapshot_id) REFERENCES strategy_version(id,snapshot_id),
        FOREIGN KEY(snapshot_id,source_id) REFERENCES argument_source(snapshot_id,id)""",
        {"version_id": "strategy_version"},
    )
    op.execute("CREATE INDEX ON strategy_reference(source_id,version_id)")
    table(
        "strategy_decision",
        """comparison_id uuid NOT NULL, version_id uuid NOT NULL, actor_id uuid NOT NULL,
        action text NOT NULL CHECK(action IN
            ('create','modify','reassess','select','return','defer','flag')),
        path_key text, item_id uuid, reason text NOT NULL CHECK(length(btrim(reason))>0),
        CHECK(revision>0), UNIQUE(comparison_id,revision),
        CHECK((action IN ('select','flag'))=(path_key IS NOT NULL)),
        CHECK(item_id IS NULL OR action='flag'),
        FOREIGN KEY(comparison_id,actor_id) REFERENCES strategy_comparison(id,owner_id),
        FOREIGN KEY(comparison_id,version_id) REFERENCES strategy_version(comparison_id,id)""",
        {"comparison_id": "strategy_comparison", "item_id": "intake_item"},
    )
    op.execute("CREATE INDEX ON strategy_decision(version_id,revision DESC)")


def downgrade():
    conn = op.get_bind()
    if not conn.engine.url.database.startswith("caseaxis_test_"):
        raise ValueError("只允许回退隔离测试库")
    op.execute("""
    DO $$ BEGIN IF EXISTS(SELECT 1 FROM strategy_comparison)
        THEN RAISE EXCEPTION '已有策略版本，禁止物理回退'; END IF; END $$;
    DROP TABLE strategy_decision,strategy_reference,strategy_version,strategy_comparison;
    """)
