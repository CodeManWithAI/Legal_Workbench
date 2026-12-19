"""按命题、维度隔离来源，逐版保存路径。"""

from alembic import op

from database.migrations.versions.v5_intake import table
from database.migrations.versions.v7_library import versioned

revision = "v9_origins"
down_revision = "v8_facts"


def upgrade():
    versioned(
        "origin_group_version",
        """prop_id uuid NOT NULL,dimension text NOT NULL CHECK(dimension IN ('MATERIAL','INFORMATION')),
        UNIQUE(id,prop_id), UNIQUE(id,prop_id,dimension),
        FOREIGN KEY(previous_id,prop_id,dimension) REFERENCES origin_group_version(id,prop_id,dimension)""",
        {"prop_id": "proposition"},
    )
    table(
        "origin_member",
        """group_id uuid NOT NULL,prop_id uuid NOT NULL,use_id uuid NOT NULL,
        path text NOT NULL,relation text NOT NULL,UNIQUE(group_id,use_id),
        FOREIGN KEY(group_id,prop_id) REFERENCES origin_group_version(id,prop_id),
        FOREIGN KEY(use_id,prop_id) REFERENCES evidence_use(id,prop_id)""",
        {
            "group_id": "origin_group_version",
            "prop_id": "proposition",
            "use_id": "evidence_use",
        },
    )
    versioned(
        "manual_issue",
        "prop_id uuid NOT NULL, issue_key text NOT NULL",
        {"prop_id": "proposition"},
    )
    op.execute("""CREATE INDEX source_dimension ON origin_group_version(prop_id,dimension);
        CREATE UNIQUE INDEX initial_issue ON manual_issue(case_id,issue_key) WHERE revision=1""")


def downgrade():
    op.execute("DROP TABLE manual_issue,origin_member,origin_group_version")
