"""日常论证共用执行记录。快照、版本、意见和授权只追加。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v19_argument_review"
down_revision = "v18_reasoning"

OWNER = {"owner_id": "case_member"}
RUN = {"run_id": "argument_run"}


def upgrade():
    op.execute("""
    DO $$ BEGIN IF to_regclass('public.agent_flow') IS NOT NULL
        THEN RAISE EXCEPTION '演练库不能安装日常论证'; END IF; END $$;
    ALTER TABLE ai_run DROP CONSTRAINT run_purpose,
      ADD CONSTRAINT run_purpose CHECK (
         (purpose='SAMPLE' AND sample IS NOT NULL) OR
         (purpose IN ('PARSING','ARGUMENT','PRACTICE') AND sample IS NULL)),
      ADD CONSTRAINT argument_actor UNIQUE(id,member_id);
    """)
    table(
        "argument_snapshot",
        """owner_id uuid NOT NULL, issue_key uuid NOT NULL,
        side text NOT NULL CHECK(side IN ('claimant','respondent')),
        opponent text NOT NULL, claim text NOT NULL, issue text NOT NULL,
        cutoff timestamptz NOT NULL, as_of date NOT NULL, payload jsonb NOT NULL,
        digest text NOT NULL, previous_id uuid,
        UNIQUE(id,owner_id), UNIQUE(id,owner_id,issue_key),
        CHECK(id<>previous_id),
        FOREIGN KEY(previous_id,owner_id,issue_key)
           REFERENCES argument_snapshot(id,owner_id,issue_key)""",
        OWNER,
    )
    table(
        "argument_source",
        """snapshot_id uuid NOT NULL, alias text NOT NULL, kind text NOT NULL,
        reasoning_id uuid, fact_id uuid, unit_id uuid, citation_id uuid,
        digest text NOT NULL, payload jsonb NOT NULL,
        sensitivity text CHECK(sensitivity IN ('L1','L2','L3')), verified_by uuid,
        CHECK(num_nonnulls(reasoning_id,fact_id,unit_id,citation_id)=1),
        CHECK((kind='row' AND reasoning_id IS NOT NULL) OR
              (kind='fact' AND fact_id IS NOT NULL) OR
              (kind='unit' AND unit_id IS NOT NULL) OR
              (kind='law' AND citation_id IS NOT NULL)),
        UNIQUE(snapshot_id,alias), UNIQUE(snapshot_id,id)""",
        {
            "snapshot_id": "argument_snapshot",
            "reasoning_id": "reasoning_version",
            "fact_id": "fact_version",
            "unit_id": "content_unit_version",
            "citation_id": "legal_citation",
            "verified_by": "case_member",
        },
    )
    for field in ("reasoning_id", "fact_id", "unit_id", "citation_id"):
        op.execute(
            f"CREATE INDEX ON argument_source({field}) WHERE {field} IS NOT NULL"
        )
    table(
        "argument_plan",
        """snapshot_id uuid NOT NULL, owner_id uuid NOT NULL,
        mode text NOT NULL CHECK(mode IN ('standard','limited','practice')),
        payload jsonb NOT NULL, quote jsonb NOT NULL, digest text NOT NULL,
        expires_at timestamptz NOT NULL, UNIQUE(id,owner_id), UNIQUE(id,snapshot_id,owner_id,mode),
        FOREIGN KEY(snapshot_id,owner_id) REFERENCES argument_snapshot(id,owner_id)""",
        OWNER,
    )
    table(
        "argument_draft",
        """plan_id uuid NOT NULL, owner_id uuid NOT NULL, body text NOT NULL,
        payload jsonb NOT NULL DEFAULT '{}', previous_id uuid,
        CHECK(revision>0 AND id<>previous_id), UNIQUE(plan_id,revision), UNIQUE(plan_id,id),
        FOREIGN KEY(plan_id,owner_id) REFERENCES argument_plan(id,owner_id),
        FOREIGN KEY(plan_id,previous_id) REFERENCES argument_draft(plan_id,id)""",
        OWNER,
    )
    table(
        "argument_run",
        """plan_id uuid NOT NULL UNIQUE, snapshot_id uuid NOT NULL, owner_id uuid NOT NULL,
        issue_key uuid NOT NULL, ai_run_id uuid NOT NULL UNIQUE, purpose text NOT NULL,
        mode text NOT NULL, state text NOT NULL CHECK(state IN
        ('QUEUED','RUNNING','AWAITING_REVIEW','BLOCKED','PAUSED','WAITING_CONSENT',
         'PENDING_COST','CANCELLED','FAILED','STALE','APPROVED','RESERVED',
         'WAITING_USER','REVIEWED','ENDED')),
        deadline timestamptz NOT NULL, round int NOT NULL DEFAULT 0 CHECK(round BETWEEN 0 AND 2),
        stop_reason text, coverage jsonb NOT NULL DEFAULT '{}', parent_run_id uuid,
        CHECK(revision>0 AND id<>parent_run_id),
        CHECK((purpose='ARGUMENT' AND mode IN ('standard','limited') AND
               state NOT IN ('WAITING_USER','REVIEWED','ENDED')) OR
              (purpose='PRACTICE' AND mode='practice' AND state NOT IN ('APPROVED','RESERVED'))),
        CHECK(mode<>'standard' OR round<=1),
        UNIQUE(id,snapshot_id), UNIQUE(id,ai_run_id), UNIQUE(id,purpose),
        UNIQUE(id,owner_id), UNIQUE(id,owner_id,issue_key,purpose),
        FOREIGN KEY(parent_run_id,owner_id,issue_key,purpose)
            REFERENCES argument_run(id,owner_id,issue_key,purpose),
        FOREIGN KEY(snapshot_id,owner_id,issue_key) REFERENCES argument_snapshot(id,owner_id,issue_key),
        FOREIGN KEY(plan_id,snapshot_id,owner_id,mode) REFERENCES argument_plan(id,snapshot_id,owner_id,mode),
        FOREIGN KEY(ai_run_id,purpose) REFERENCES ai_run(id,purpose),
        FOREIGN KEY(ai_run_id,owner_id) REFERENCES ai_run(id,member_id)""",
        OWNER | {"ai_run_id": "ai_run"},
        "state,revision,round,stop_reason,coverage",
    )
    op.execute("""
    CREATE UNIQUE INDEX one_active_argument ON argument_run(owner_id,issue_key,mode)
      WHERE state NOT IN ('CANCELLED','FAILED','STALE','APPROVED','RESERVED','REVIEWED','ENDED');
    CREATE INDEX ON argument_run(firm_id,case_id,owner_id,created_at DESC,id);
    """)
    table(
        "argument_step",
        """run_id uuid NOT NULL, ai_run_id uuid NOT NULL, work_unit_id uuid NOT NULL UNIQUE,
        skill text NOT NULL CHECK(skill IN ('C18','C19','C20')), phase text NOT NULL,
        round int NOT NULL CHECK(round BETWEEN 0 AND 2), context_digest text NOT NULL,
        prompt_version text NOT NULL, payload jsonb NOT NULL DEFAULT '{}', accepted_result_id uuid,
        UNIQUE(run_id,phase,round), UNIQUE(run_id,id),
        FOREIGN KEY(run_id,ai_run_id) REFERENCES argument_run(id,ai_run_id),
        FOREIGN KEY(ai_run_id,work_unit_id) REFERENCES work_unit(run_id,id),
        FOREIGN KEY(work_unit_id,accepted_result_id) REFERENCES work_result(unit_id,id)""",
        RUN,
        "accepted_result_id",
    )
    table(
        "argument_consent",
        """run_id uuid NOT NULL, step_id uuid NOT NULL, owner_id uuid NOT NULL,
        manifest_digest text NOT NULL, route_version text NOT NULL, tariff_version text NOT NULL,
        amount_cap numeric(20,6) NOT NULL CHECK(amount_cap>=0), call_key uuid NOT NULL,
        choice text NOT NULL CHECK(choice IN ('approve','deny','revoke')),
        expires_at timestamptz NOT NULL, UNIQUE(call_key,choice),
        FOREIGN KEY(run_id,owner_id) REFERENCES argument_run(id,owner_id),
        FOREIGN KEY(run_id,step_id) REFERENCES argument_step(run_id,id)""",
        RUN,
    )
    table(
        "argument_part",
        """run_id uuid NOT NULL, snapshot_id uuid NOT NULL, step_id uuid, stable_key text NOT NULL,
        kind text NOT NULL, body text NOT NULL, author text NOT NULL, previous_id uuid,
        target_part_id uuid, payload jsonb NOT NULL DEFAULT '{}',
        CHECK(revision>0 AND id<>previous_id AND id<>target_part_id),
        CHECK(kind NOT IN ('challenge','response') OR target_part_id IS NOT NULL),
        UNIQUE(run_id,stable_key,revision), UNIQUE(run_id,id), UNIQUE(run_id,id,stable_key),
        FOREIGN KEY(run_id,snapshot_id) REFERENCES argument_run(id,snapshot_id),
        FOREIGN KEY(run_id,step_id) REFERENCES argument_step(run_id,id),
        FOREIGN KEY(run_id,previous_id,stable_key) REFERENCES argument_part(run_id,id,stable_key),
        FOREIGN KEY(run_id,target_part_id) REFERENCES argument_part(run_id,id)""",
        RUN,
    )
    table(
        "argument_ref",
        """run_id uuid NOT NULL, snapshot_id uuid NOT NULL, part_id uuid NOT NULL,
        source_id uuid NOT NULL, payload jsonb NOT NULL DEFAULT '{}', UNIQUE(part_id,source_id),
        FOREIGN KEY(run_id,snapshot_id) REFERENCES argument_run(id,snapshot_id),
        FOREIGN KEY(run_id,part_id) REFERENCES argument_part(run_id,id),
        FOREIGN KEY(snapshot_id,source_id) REFERENCES argument_source(snapshot_id,id)""",
        RUN,
    )
    op.execute("CREATE INDEX ON argument_ref(source_id,part_id)")
    table(
        "argument_event",
        """run_id uuid NOT NULL, seq int NOT NULL CHECK(seq>0), action text NOT NULL,
        state text NOT NULL, actor_id uuid, reason text, payload jsonb NOT NULL DEFAULT '{}',
        request_id uuid, UNIQUE(run_id,seq)""",
        RUN | {"actor_id": "case_member"},
    )
    review_tables()
    practice_tables()


def review_tables():
    table(
        "argument_review_set",
        """run_id uuid NOT NULL, preread_step_id uuid, content_digest text NOT NULL,
        payload jsonb NOT NULL DEFAULT '{}', UNIQUE(run_id,id),
        FOREIGN KEY(run_id,preread_step_id) REFERENCES argument_step(run_id,id)""",
        RUN,
    )
    table(
        "argument_check",
        """run_id uuid NOT NULL, review_set uuid NOT NULL,
        dimension text NOT NULL CHECK(dimension IN
           ('completeness','accuracy','sufficiency','adverse','law','burden','consistency')),
        status text NOT NULL CHECK(status IN ('pass','issue','insufficient','not_run')),
        reason text NOT NULL, impact text, repair text, payload jsonb NOT NULL DEFAULT '{}',
        UNIQUE(run_id,review_set,dimension), UNIQUE(run_id,id),
        FOREIGN KEY(run_id,review_set) REFERENCES argument_review_set(run_id,id)""",
        RUN,
    )
    table(
        "argument_check_part",
        """run_id uuid NOT NULL, check_id uuid NOT NULL, part_id uuid NOT NULL,
        UNIQUE(check_id,part_id),
        FOREIGN KEY(run_id,check_id) REFERENCES argument_check(run_id,id),
        FOREIGN KEY(run_id,part_id) REFERENCES argument_part(run_id,id)""",
        RUN,
    )
    op.execute("CREATE INDEX ON argument_check_part(part_id,check_id)")
    table(
        "argument_issue",
        """run_id uuid NOT NULL, check_id uuid NOT NULL, risk_key text NOT NULL,
        severity text NOT NULL, scope text NOT NULL, state text NOT NULL, previous_id uuid,
        actor_id uuid, reason text, payload jsonb NOT NULL DEFAULT '{}',
        CHECK(revision>0 AND previous_id<>id), UNIQUE(run_id,risk_key,revision),
        UNIQUE(run_id,id), UNIQUE(run_id,id,risk_key),
        FOREIGN KEY(run_id,check_id) REFERENCES argument_check(run_id,id),
        FOREIGN KEY(run_id,previous_id,risk_key) REFERENCES argument_issue(run_id,id,risk_key)""",
        RUN | {"actor_id": "case_member"},
    )
    table(
        "argument_action",
        """run_id uuid NOT NULL, purpose text NOT NULL DEFAULT 'ARGUMENT' CHECK(purpose='ARGUMENT'),
        issue_id uuid NOT NULL, action_key uuid NOT NULL, kind text NOT NULL, element_id uuid,
        fact_id uuid, citation_id uuid, part_id uuid, task_id uuid UNIQUE, owner_id uuid,
        reason text NOT NULL, receipt jsonb NOT NULL, UNIQUE(issue_id,action_key),
        FOREIGN KEY(run_id,purpose) REFERENCES argument_run(id,purpose),
        FOREIGN KEY(run_id,issue_id) REFERENCES argument_issue(run_id,id),
        FOREIGN KEY(run_id,part_id) REFERENCES argument_part(run_id,id),
        CHECK(num_nonnulls(element_id,fact_id,citation_id,part_id)=1),
        CHECK((kind='supplement')=(task_id IS NOT NULL)),
        CHECK((kind='supplement' AND element_id IS NOT NULL AND owner_id IS NOT NULL)
           OR (kind='verify_fact' AND fact_id IS NOT NULL)
           OR (kind='verify_law' AND citation_id IS NOT NULL)
           OR (kind='revise' AND part_id IS NOT NULL))""",
        RUN
        | OWNER
        | {
            "element_id": "reasoning_element",
            "fact_id": "fact_version",
            "citation_id": "legal_citation",
            "task_id": "case_task",
        },
    )
    table(
        "argument_decision",
        """run_id uuid NOT NULL, purpose text NOT NULL DEFAULT 'ARGUMENT' CHECK(purpose='ARGUMENT'),
        review_set uuid NOT NULL, actor_id uuid NOT NULL, choice text NOT NULL,
        content_digest text NOT NULL, scope text NOT NULL, reason text NOT NULL,
        residual_risks jsonb NOT NULL, strategy_effect text NOT NULL, previous_id uuid,
        CHECK(choice IN ('approve','reserve','return')), CHECK(id<>previous_id),
        UNIQUE(run_id,id), UNIQUE(run_id,review_set,content_digest),
        FOREIGN KEY(run_id,purpose) REFERENCES argument_run(id,purpose),
        FOREIGN KEY(run_id,actor_id) REFERENCES argument_run(id,owner_id),
        FOREIGN KEY(run_id,review_set) REFERENCES argument_review_set(run_id,id),
        FOREIGN KEY(run_id,previous_id) REFERENCES argument_decision(run_id,id)""",
        RUN,
    )


def practice_tables():
    table(
        "hearing_session",
        """run_id uuid NOT NULL UNIQUE,
        purpose text NOT NULL DEFAULT 'PRACTICE' CHECK(purpose='PRACTICE'),
        source_issue_id uuid, payload jsonb NOT NULL DEFAULT '{}',
        FOREIGN KEY(run_id,purpose) REFERENCES argument_run(id,purpose)""",
        RUN | {"source_issue_id": "argument_issue"},
    )
    table(
        "hearing_turn",
        """session_id uuid NOT NULL, seq int NOT NULL CHECK(seq>0), role text NOT NULL,
        kind text NOT NULL, body text NOT NULL, question_id uuid, previous_id uuid,
        payload jsonb NOT NULL DEFAULT '{}', UNIQUE(session_id,seq), UNIQUE(session_id,id),
        CHECK(id<>previous_id AND id<>question_id),
        FOREIGN KEY(session_id,question_id) REFERENCES hearing_turn(session_id,id),
        FOREIGN KEY(session_id,previous_id) REFERENCES hearing_turn(session_id,id)""",
        {"session_id": "hearing_session"},
    )


def downgrade():
    if not op.get_bind().engine.url.database.startswith("caseaxis_test_"):
        raise ValueError("只允许回退隔离测试库")
    op.execute("""
    DROP TABLE hearing_turn,hearing_session,argument_decision,argument_action,argument_issue,
       argument_check_part,argument_check,argument_review_set,
       argument_event,argument_ref,argument_part,argument_consent,argument_step,
       argument_run,argument_draft,argument_plan,argument_source,argument_snapshot;
    ALTER TABLE ai_run DROP CONSTRAINT argument_actor, DROP CONSTRAINT run_purpose,
        ADD CONSTRAINT run_purpose CHECK ((purpose='SAMPLE' AND sample IS NOT NULL)
          OR (purpose='PARSING' AND sample IS NULL));
    """)
