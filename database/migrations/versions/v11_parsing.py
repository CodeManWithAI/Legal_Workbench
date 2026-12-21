"""收件解析。合成任务沿用 sample，业务任务通过受约束的快照关联原件。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v11_parsing"
down_revision = "v10_ai"


def upgrade():
    op.execute("""
    ALTER TABLE ai_run ALTER COLUMN sample DROP NOT NULL,
        ADD COLUMN purpose text NOT NULL DEFAULT 'SAMPLE',
        ADD CONSTRAINT run_purpose CHECK (
        (purpose='SAMPLE' AND sample IS NOT NULL) OR (purpose='PARSING' AND sample IS NULL)),
        ADD UNIQUE(id,purpose);
    ALTER TABLE work_unit ADD COLUMN part text, ADD COLUMN retry_base int NOT NULL DEFAULT 0,
        ADD UNIQUE(run_id,part);
    ALTER TABLE source_anchor ALTER COLUMN page_no DROP NOT NULL,
       ALTER COLUMN region DROP NOT NULL, ADD COLUMN location jsonb,
       ADD CONSTRAINT anchor_shape CHECK (
       (location IS NULL AND page_no IS NOT NULL AND region IS NOT NULL) OR
       (location IS NOT NULL AND location ? 'type' AND
       (CASE WHEN location->>'type'='page' THEN
         page_no IS NOT NULL AND region IS NOT NULL AND page_no=(location->>'page')::int
         AND jsonb_array_length(region)=4
       ELSE location->>'type' IN ('cell','paragraph','text','message','audio','video')
         AND page_no IS NULL AND region IS NULL END)));
    """)
    table(
        "parse_batch",
        "member_id uuid NOT NULL, local_only boolean NOT NULL CHECK(local_only)",
        {"member_id": "case_member"},
    )
    table(
        "parse_input",
        """batch_id uuid NOT NULL, run_id uuid NOT NULL UNIQUE, item_id uuid NOT NULL,
        purpose text NOT NULL DEFAULT 'PARSING' CHECK(purpose='PARSING'),
        file_version_id uuid NOT NULL, source_revision int NOT NULL, sha256 text NOT NULL,
        sensitivity text NOT NULL, previous_id uuid, profile text NOT NULL,
        UNIQUE(batch_id,item_id),UNIQUE(item_id,run_id),
        FOREIGN KEY(run_id,purpose) REFERENCES ai_run(id,purpose),
        FOREIGN KEY(item_id,previous_id) REFERENCES parse_input(item_id,run_id),
        FOREIGN KEY(item_id,file_version_id) REFERENCES intake_item(id,file_version_id),
        FOREIGN KEY(item_id,source_revision) REFERENCES item_review(item_id,item_revision)""",
        {
            "batch_id": "parse_batch",
            "run_id": "ai_run",
            "item_id": "intake_item",
            "file_version_id": "file_version",
        },
    )
    op.execute("""
    ALTER TABLE content_unit_version ADD COLUMN result_id uuid REFERENCES work_result,
        ADD COLUMN run_id uuid, ADD COLUMN work_id uuid, ALTER COLUMN author_id DROP NOT NULL,
        ADD FOREIGN KEY(firm_id,case_id,run_id) REFERENCES ai_run(firm_id,case_id,id),
        ADD FOREIGN KEY(run_id,work_id) REFERENCES work_unit(run_id,id),
        ADD FOREIGN KEY(work_id,result_id) REFERENCES work_result(unit_id,id),
        ADD CONSTRAINT machine_provenance CHECK (
          (author_id IS NOT NULL AND num_nonnulls(result_id,run_id,work_id)=0
              AND payload->>'source' IS DISTINCT FROM 'AUTO') OR
          (author_id IS NULL AND num_nonnulls(result_id,run_id,work_id)=3
              AND coalesce(payload->>'source','')='AUTO'));
    """)
    table(
        "parse_review",
        """run_id uuid NOT NULL, work_id uuid NOT NULL, result_id uuid NOT NULL,
       unit_id uuid UNIQUE, issue jsonb, severity text NOT NULL CHECK(severity IN ('INFO','NORMAL','SERIOUS','BLOCK')),
       state text NOT NULL DEFAULT 'OPEN', claimed_by uuid, claimed_at timestamptz,
       CHECK((claimed_by IS NULL)=(claimed_at IS NULL)), CHECK(num_nonnulls(unit_id,issue)=1),
       FOREIGN KEY(run_id,work_id) REFERENCES work_unit(run_id,id),
       FOREIGN KEY(work_id,result_id) REFERENCES work_result(unit_id,id)""",
        {
            "run_id": "ai_run",
            "claimed_by": "case_member",
            "unit_id": "content_unit_version",
        },
        "state,claimed_by,claimed_at,revision",
    )
    table(
        "parse_history",
        """review_id uuid NOT NULL,author_id uuid NOT NULL,action text NOT NULL,
         body text NOT NULL,reason text NOT NULL,unit_id uuid,UNIQUE(review_id,revision)""",
        {
            "review_id": "parse_review",
            "author_id": "case_member",
            "unit_id": "content_unit_version",
        },
    )
    op.execute("""CREATE INDEX parse_review_run ON parse_review(run_id);
      CREATE INDEX parse_receipt ON parse_input(case_id,item_id,created_at DESC);
      CREATE INDEX parse_units ON content_unit_version(run_id) WHERE run_id IS NOT NULL;""")


def downgrade():
    op.execute("""
    DO $$ BEGIN
      IF current_database() NOT LIKE 'caseaxis_test_%' OR EXISTS (SELECT 1 FROM parse_batch)
      THEN RAISE EXCEPTION '仅可回退未受理业务解析的隔离库'; END IF;
    END $$;
    DROP TABLE parse_history,parse_review;
    ALTER TABLE content_unit_version DROP COLUMN result_id,DROP COLUMN run_id,DROP COLUMN work_id,
      ALTER COLUMN author_id SET NOT NULL;
    DROP TABLE parse_input,parse_batch;
    ALTER TABLE source_anchor DROP COLUMN location, ALTER COLUMN page_no SET NOT NULL,
      ALTER COLUMN region SET NOT NULL;
    ALTER TABLE work_unit DROP COLUMN part,DROP COLUMN retry_base;
    ALTER TABLE ai_run DROP COLUMN purpose,ALTER COLUMN sample SET NOT NULL;
    """)
