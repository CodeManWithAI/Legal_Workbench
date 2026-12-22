"""可选本地检索。仅登记新事件，存量必须由主办按案触发。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v13_retrieval"
down_revision = "v12_semantic"

TRIGGERS = {
    "content_unit_version": ("INSERT", "NEW.items[1]"),
    "material_version": ("INSERT", "NEW.items[1]"),
    "review_revision": ("INSERT", "NEW.items[1]"),
    "intake_item": ("UPDATE OF blocked_at,source_check,state", "NEW.id"),
    "parse_input": ("INSERT", "NEW.item_id"),
    "parse_review": (
        "UPDATE OF state",
        "(SELECT item_id FROM parse_input WHERE run_id=NEW.run_id)",
    ),
    "ai_run": (
        "UPDATE OF state",
        "(SELECT item_id FROM parse_input WHERE run_id=NEW.id)",
    ),
}


def upgrade():
    table(
        "retrieval_job",
        """
        item_id uuid NOT NULL UNIQUE, requested_by uuid,
        state text NOT NULL DEFAULT 'pending', lease timestamptz, reason text,
        updated_at timestamptz NOT NULL DEFAULT now()""",
        {"item_id": "intake_item", "requested_by": "case_member"},
        "state,lease,revision,reason,requested_by,updated_at",
    )
    table(
        "retrieval_window",
        """
        item_id uuid NOT NULL, unit_id uuid NOT NULL, layer text NOT NULL,
        ordinal int NOT NULL, terms text[] NOT NULL, vector_key text UNIQUE NOT NULL,
        model text, UNIQUE(unit_id,ordinal)""",
        {"item_id": "intake_item", "unit_id": "content_unit_version"},
        "model,layer",
    )
    table(
        "retrieval_pack",
        """
        owner_id uuid NOT NULL, manifest jsonb NOT NULL""",
        {"owner_id": "case_member"},
    )
    op.execute("""
        GRANT DELETE ON retrieval_window TO caseaxis_app;
        CREATE INDEX retrieval_terms ON retrieval_window USING gin(terms);
        CREATE INDEX retrieval_doc ON retrieval_window(item_id);
        CREATE INDEX retrieval_ready ON retrieval_job(state,updated_at);
        CREATE INDEX retrieval_case ON retrieval_job(firm_id,case_id);
    """)
    for name, (event, expression) in TRIGGERS.items():
        op.execute(f"""
            CREATE FUNCTION retrieval_{name}() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE doc uuid;
            BEGIN
              doc := {expression};
              IF doc IS NOT NULL THEN
                INSERT INTO retrieval_job(firm_id,case_id,item_id)
                VALUES(NEW.firm_id,NEW.case_id,doc)
                ON CONFLICT(item_id) DO UPDATE SET
                  state='pending',reason=NULL,lease=NULL,requested_by=NULL,
                  revision=retrieval_job.revision+1,updated_at=clock_timestamp();
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER retrieval_update AFTER {event} ON {name}
            FOR EACH ROW EXECUTE FUNCTION retrieval_{name}();
        """)


def downgrade():
    op.execute("""DO $$ BEGIN IF current_database() NOT LIKE 'caseaxis_test_%'
        THEN RAISE EXCEPTION '只能回退隔离测试库'; END IF; END $$""")
    for name in TRIGGERS:
        op.execute(
            f"DROP TRIGGER retrieval_update ON {name}; DROP FUNCTION retrieval_{name}()"
        )
    op.execute("DROP TABLE retrieval_pack,retrieval_window,retrieval_job")
