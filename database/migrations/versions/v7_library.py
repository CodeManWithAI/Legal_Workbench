"""原件位置、整理历史及逻辑证据。正式版本只能追加。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v7_library"
down_revision = "v6_originals"


def versioned(name, cols="", refs=None):
    table(
        name,
        """chain_id uuid NOT NULL, previous_id uuid, author_id uuid NOT NULL,
        state text NOT NULL, payload jsonb NOT NULL, items uuid[] NOT NULL, deps uuid[] NOT NULL,
        CHECK(cardinality(items)>0 AND revision>0), UNIQUE(chain_id,revision), UNIQUE(chain_id,id),
        FOREIGN KEY(chain_id,previous_id) REFERENCES """
        + name
        + """(chain_id,id),
        CHECK ((revision=1)=(previous_id IS NULL))"""
        + ("," + cols if cols else ""),
        {"author_id": "case_member", "previous_id": name, **(refs or {})},
    )
    op.execute(
        f"CREATE INDEX {name}_items ON {name} USING gin(items); CREATE INDEX {name}_deps ON {name} USING gin(deps)"
    )


def upgrade():
    op.execute("""ALTER TABLE case_grant DROP CONSTRAINT grant_actions,
    ADD CONSTRAINT grant_actions CHECK(action IN ('upload','read_original','organize',
    'edit_split','confirm_split','verify_material','verify_fact','confirm_origin','resolve_conflict'))""")
    table(
        "source_anchor",
        """item_id uuid NOT NULL, file_version_id uuid NOT NULL,
        page_no int NOT NULL CHECK(page_no>0), region jsonb NOT NULL, rotation int NOT NULL,
        FOREIGN KEY(item_id,file_version_id) REFERENCES intake_item(id,file_version_id)""",
        {"item_id": "intake_item", "file_version_id": "file_version"},
    )
    table("content_unit", "item_id uuid NOT NULL", {"item_id": "intake_item"})
    versioned(
        "content_unit_version",
        "anchor_id uuid NOT NULL",
        {"chain_id": "content_unit", "anchor_id": "source_anchor"},
    )
    table("material", "item_id uuid NOT NULL UNIQUE", {"item_id": "intake_item"})
    versioned("material_version", "", {"chain_id": "material"})
    table(
        "material_part",
        """material_version_id uuid NOT NULL,unit_version_id uuid NOT NULL,
        position int NOT NULL CHECK(position>0),UNIQUE(material_version_id,position),
        UNIQUE(material_version_id,unit_version_id)""",
        {
            "material_version_id": "material_version",
            "unit_version_id": "content_unit_version",
        },
    )
    versioned("review_revision", "kind text NOT NULL")
    table(
        "evidence",
        "draft_id uuid NOT NULL, position int NOT NULL CHECK(position>0),UNIQUE(draft_id,position)",
        {"draft_id": "review_revision"},
    )
    versioned("evidence_version", "", {"chain_id": "evidence"})
    table(
        "evidence_ref",
        """entry_id uuid NOT NULL, part_id uuid NOT NULL,
        position int NOT NULL CHECK(position>0),UNIQUE(entry_id,position)""",
        {"entry_id": "evidence_version", "part_id": "material_part"},
    )
    table(
        "org_impact",
        """target_id uuid NOT NULL, cause_id uuid NOT NULL, reason text NOT NULL,
        UNIQUE(case_id,target_id,cause_id)""",
    )
    op.execute("""CREATE INDEX anchor_by_item ON source_anchor(item_id);
    CREATE INDEX part_by_unit ON material_part(unit_version_id);
    CREATE INDEX ref_by_part ON evidence_ref(part_id)""")


def downgrade():
    op.execute("""DROP TABLE org_impact,evidence_ref,evidence_version,evidence,review_revision,
        material_part,material_version,material,content_unit_version,content_unit,source_anchor;
        ALTER TABLE case_grant DROP CONSTRAINT grant_actions,
        ADD CONSTRAINT grant_actions CHECK(action IN ('upload','read_original','organize'))""")
