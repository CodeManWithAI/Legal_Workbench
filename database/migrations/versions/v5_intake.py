"""收件与传输的所属案件不可变。"""

from alembic import op

revision = "v5_intake"
down_revision = "v4_case_management"


def table(name, fields, refs=None, updates=""):
    fks = ""
    for col, parent in (refs or {}).items():
        fks += f", FOREIGN KEY(firm_id,case_id,{col}) REFERENCES {parent}(firm_id,case_id,id)"
    op.execute(f"""CREATE TABLE {name}(
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      firm_id uuid NOT NULL,case_id uuid NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
      revision integer NOT NULL DEFAULT 1,
      UNIQUE(firm_id,case_id,id),
      FOREIGN KEY(firm_id,case_id) REFERENCES case_file(firm_id,id),
      {fields}{fks}
    );
    GRANT SELECT,INSERT ON {name} TO caseaxis_app;""")
    if updates:
        op.execute(f"GRANT UPDATE({updates}) ON {name} TO caseaxis_app")


def upgrade():
    table(
        "case_task",
        """owner_id uuid NOT NULL,kind text NOT NULL,title text NOT NULL,
        state text NOT NULL DEFAULT 'open',related_id uuid""",
        {"owner_id": "case_member"},
        "state,revision",
    )
    table(
        "intake_submission",
        """submission_no text NOT NULL,request_key uuid NOT NULL,
        request_digest text NOT NULL,uploader_id uuid NOT NULL,uploader_role text NOT NULL,
        grant_id uuid,task_id uuid,prior_submission_id uuid,
        total_bytes bigint NOT NULL CHECK(total_bytes>0),
        state text NOT NULL DEFAULT 'uploading' CHECK(state IN ('uploading','paused','isolated','submitted')),
        submitted_at timestamptz,expires_at timestamptz NOT NULL,
        UNIQUE(case_id,submission_no), UNIQUE(uploader_id,request_key),CHECK(id<>prior_submission_id)""",
        {
            "uploader_id": "case_member",
            "grant_id": "case_grant",
            "task_id": "case_task",
            "prior_submission_id": "intake_submission",
        },
        "state,revision,submitted_at,expires_at",
    )
    table(
        "intake_item",
        """submission_id uuid NOT NULL,item_key uuid NOT NULL,receipt_no text,
        original_name text NOT NULL,size_bytes bigint NOT NULL CHECK(size_bytes>0),
        sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
        provider_name text,provider_org text,unknown_reason text, source_type text NOT NULL,
        delivery_channel text NOT NULL, copy_kind text NOT NULL, sensitivity text NOT NULL CHECK(sensitivity IN ('L1','L2','L3')),
        receiver_id uuid NOT NULL,received_at timestamptz NOT NULL,source_confirmed_at timestamptz NOT NULL DEFAULT now(),
        prior_item_id uuid,change_reason text, duplicate_of_id uuid, state text NOT NULL DEFAULT 'UPLOADING',
        stage_key text, failure_code text, blocked_at timestamptz,source_check text,category text,notes text,
        CHECK(coalesce(provider_name,provider_org,unknown_reason) IS NOT NULL),
        CHECK(prior_item_id IS NULL OR (id<>prior_item_id AND change_reason IS NOT NULL)),
        UNIQUE(case_id,receipt_no),UNIQUE(submission_id,item_key),
        FOREIGN KEY(firm_id,receiver_id) REFERENCES firm_member(firm_id,id)""",
        {
            "submission_id": "intake_submission",
            "prior_item_id": "intake_item",
            "duplicate_of_id": "intake_item",
        },
        "revision,receipt_no,stage_key,state,failure_code,duplicate_of_id,blocked_at,source_check,category,notes",
    )
    table(
        "upload_session",
        """item_id uuid NOT NULL,owner_id uuid NOT NULL,grant_id uuid,
        binding text NOT NULL, part_size int NOT NULL CHECK(part_size>0),
        expires_at timestamptz NOT NULL, active boolean NOT NULL DEFAULT true, UNIQUE(item_id,id)""",
        {"item_id": "intake_item", "grant_id": "case_grant", "owner_id": "case_member"},
        "active",
    )
    table(
        "upload_part",
        """item_id uuid NOT NULL,session_id uuid NOT NULL,part_no int NOT NULL CHECK(part_no>0),
        size_bytes int NOT NULL CHECK(size_bytes>0),checksum text NOT NULL,object_key text UNIQUE NOT NULL,
        expires_at timestamptz NOT NULL,state text NOT NULL DEFAULT 'live',
        FOREIGN KEY(item_id,session_id) REFERENCES upload_session(item_id,id)""",
        {"item_id": "intake_item"},
        "state",
    )
    op.execute("""CREATE UNIQUE INDEX one_session ON upload_session(item_id) WHERE active;
        CREATE UNIQUE INDEX live_part ON upload_part(item_id,part_no) WHERE state='live';
        CREATE INDEX expire_parts ON upload_part(state,expires_at);
        CREATE INDEX intake_owner ON intake_submission(case_id,uploader_id,created_at);
        CREATE INDEX intake_list ON intake_item(case_id,sha256,size_bytes);
        CREATE INDEX intake_status ON intake_item(submission_id,state);
        CREATE INDEX intake_recovery ON intake_submission(state,expires_at);""")


def downgrade():
    op.execute(
        "DROP TABLE upload_part,upload_session,intake_item,intake_submission,case_task"
    )
