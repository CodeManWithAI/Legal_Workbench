"""命题、逐字断言、用途及律师工作底稿。"""

from alembic import op

from database.migrations.versions.v5_intake import table
from database.migrations.versions.v7_library import versioned

revision = "v8_facts"
down_revision = "v7_library"


def upgrade():
    table("case_entity", "display_name text NOT NULL")
    table(
        "case_event",
        """expression text,from_at timestamptz,to_at timestamptz,recorded_at timestamptz,
           precision_kind text,CHECK(from_at IS NULL OR to_at IS NULL OR from_at<=to_at)""",
    )
    versioned(
        "proposition",
        "subject_id uuid,event_id uuid,supersedes_id uuid",
        {
            "subject_id": "case_entity",
            "event_id": "case_event",
            "supersedes_id": "proposition",
        },
    )
    table(
        "fact_mention",
        """ref_id uuid NOT NULL,unit_version_id uuid NOT NULL,quote text NOT NULL,
           speaker text,start_at integer NOT NULL,end_at integer NOT NULL,
           CHECK(start_at>=0 and end_at>start_at),UNIQUE(id,ref_id)""",
        {"ref_id": "evidence_ref", "unit_version_id": "content_unit_version"},
    )
    versioned(
        "evidence_use",
        """prop_id uuid NOT NULL,ref_id uuid NOT NULL,mention_id uuid NOT NULL,
        FOREIGN KEY(mention_id,ref_id) REFERENCES fact_mention(id,ref_id),UNIQUE(id,prop_id)""",
        {
            "prop_id": "proposition",
            "ref_id": "evidence_ref",
            "mention_id": "fact_mention",
        },
    )
    versioned(
        "fact_version",
        """prop_id uuid NOT NULL, amount numeric(20,2),active boolean NOT NULL DEFAULT false,
        UNIQUE(prop_id,id),FOREIGN KEY(prop_id,previous_id) REFERENCES fact_version(prop_id,id),
        CHECK(state IN ('候选','待核实','律师确认','存在争议','已驳回'))""",
        {"prop_id": "proposition"},
    )
    op.execute("""CREATE UNIQUE INDEX current_fact ON fact_version(prop_id) WHERE active;
       GRANT UPDATE(active) ON fact_version TO caseaxis_app;
       CREATE INDEX mention_ref ON fact_mention(ref_id)""")
    table(
        "fact_source",
        """prop_id uuid NOT NULL, fact_id uuid NOT NULL,use_id uuid NOT NULL,UNIQUE(fact_id,use_id),
        FOREIGN KEY(prop_id,fact_id) REFERENCES fact_version(prop_id,id),
        FOREIGN KEY(use_id,prop_id) REFERENCES evidence_use(id,prop_id)""",
        {"prop_id": "proposition", "fact_id": "fact_version", "use_id": "evidence_use"},
    )
    versioned("fact_assessment", "fact_id uuid NOT NULL", {"fact_id": "fact_version"})
    table(
        "fact_review",
        """prop_id uuid NOT NULL,input_id uuid NOT NULL UNIQUE,output_id uuid NOT NULL UNIQUE,
        reviewer_id uuid NOT NULL,reason text NOT NULL,scope_note text NOT NULL,
        FOREIGN KEY(prop_id,input_id) REFERENCES fact_version(prop_id,id),
        FOREIGN KEY(prop_id,output_id) REFERENCES fact_version(prop_id,id)""",
        {
            "prop_id": "proposition",
            "input_id": "fact_version",
            "output_id": "fact_version",
            "reviewer_id": "case_member",
        },
    )


def downgrade():
    op.execute("""DROP TABLE fact_review,fact_assessment,fact_source,fact_version,evidence_use,
        fact_mention,proposition,case_event,case_entity""")
