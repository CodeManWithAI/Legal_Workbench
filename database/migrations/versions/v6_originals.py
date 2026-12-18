"""不可变版本及其独立收件审核。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v6_originals"
down_revision = "v5_intake"


def upgrade():
    table("file_record", "file_no text UNIQUE NOT NULL")
    table(
        "file_version",
        """file_id uuid NOT NULL,version_no int NOT NULL,previous_id uuid,
        sha256 text NOT NULL,size_bytes bigint NOT NULL,detected_type text NOT NULL,
        UNIQUE(file_id,version_no),UNIQUE(file_id,id),
        FOREIGN KEY(file_id,previous_id) REFERENCES file_version(file_id,id)""",
        {"file_id": "file_record"},
    )
    table(
        "object_asset",
        """file_version_id uuid NOT NULL UNIQUE,object_key text NOT NULL UNIQUE,
        object_version text NOT NULL,scan_state text NOT NULL,checked_at timestamptz NOT NULL DEFAULT now()""",
        {"file_version_id": "file_version"},
    )
    op.execute("""ALTER TABLE intake_item ADD COLUMN file_version_id uuid,
        ADD UNIQUE(id,file_version_id),
        ADD FOREIGN KEY(firm_id,case_id,file_version_id) REFERENCES file_version(firm_id,case_id,id);
        GRANT UPDATE(file_version_id) ON intake_item TO caseaxis_app;
        ALTER TABLE case_grant DROP CONSTRAINT case_grant_action_check,DROP CONSTRAINT case_grant_scope_kind_check,
        ADD COLUMN levels text[] NOT NULL DEFAULT ARRAY['L1','L2'],
        ADD CHECK(cardinality(levels)>0 AND levels <@ ARRAY['L1','L2','L3']),
        ADD CONSTRAINT grant_actions CHECK(action IN ('upload','read_original','organize')),
        ADD CONSTRAINT grant_scopes CHECK(scope_kind IN ('case','task','item'));""")
    table(
        "grant_object",
        """grant_id uuid NOT NULL,item_id uuid,task_id uuid,
        CHECK(num_nonnulls(item_id,task_id)=1), UNIQUE(grant_id,item_id),UNIQUE(grant_id,task_id)""",
        {"grant_id": "case_grant", "item_id": "intake_item", "task_id": "case_task"},
    )
    table(
        "item_review",
        """item_id uuid NOT NULL,file_version_id uuid NOT NULL,reviewer_id uuid NOT NULL,
        decision text NOT NULL CHECK(decision IN ('CHECKED','PENDING','RETURN')),
        reason text NOT NULL,item_revision int NOT NULL,request_key uuid NOT NULL,
        UNIQUE(item_id,request_key), UNIQUE(item_id,item_revision),
        FOREIGN KEY(item_id,file_version_id) REFERENCES intake_item(id,file_version_id)""",
        {"item_id": "intake_item", "reviewer_id": "case_member"},
    )
    table(
        "outbox_event",
        """item_id uuid NOT NULL,kind text NOT NULL,state text NOT NULL DEFAULT 'ready',
        due_at timestamptz NOT NULL DEFAULT now(),attempts int NOT NULL DEFAULT 0,
        object_key text,UNIQUE(item_id,kind)""",
        {"item_id": "intake_item"},
        "state,due_at,attempts,revision,object_key",
    )
    op.execute("""CREATE INDEX due_events ON outbox_event(state,due_at);
        CREATE INDEX review_history ON item_review(item_id,created_at);
        CREATE INDEX original_hash ON file_version(case_id,sha256,size_bytes);
        CREATE INDEX audit_request_id ON case_audit(request_id);""")


def downgrade():
    op.execute("""DROP TABLE grant_object,item_review,outbox_event,object_asset;
    DROP INDEX audit_request_id;
    ALTER TABLE intake_item DROP COLUMN file_version_id;
    DROP TABLE file_version,file_record;
    ALTER TABLE case_grant DROP CONSTRAINT grant_actions,DROP CONSTRAINT grant_scopes,
        DROP COLUMN levels,ADD CONSTRAINT case_grant_action_check CHECK(action='upload'),
        ADD CONSTRAINT case_grant_scope_kind_check CHECK(scope_kind='case');""")
