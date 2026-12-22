"""个人法律检索。外发记录只存受控字段摘要，不计入人民币预算。"""

from alembic import op

from database.migrations.versions.v5_intake import table

revision = "v14_legal"
down_revision = "v13_retrieval"


def upgrade():
    table(
        "legal_request",
        """
        owner_id uuid NOT NULL, case_revision int NOT NULL, session_tag text NOT NULL,
        account_tag text NOT NULL, kind text NOT NULL CHECK(kind IN ('law','case')),
        tool text NOT NULL, params_hash text NOT NULL, quote_hash text NOT NULL,
        cap integer NOT NULL CHECK(cap BETWEEN 1 AND 10000),
        price integer CHECK(price>0), expires_at timestamptz NOT NULL,
        gift_expires_at timestamptz, available integer, state text NOT NULL,
        reason text NOT NULL, held int NOT NULL DEFAULT 0 CHECK(held>=0 AND held<=cap),
        spent int CHECK(spent>=0 AND spent<=cap), confirmed_at timestamptz,
        settled_at timestamptz, provider_ref text,
        CHECK(spent IS NULL OR held=0)""",
        {"owner_id": "case_member"},
        "state,reason,held,spent,confirmed_at,settled_at,provider_ref,revision",
    )
    table(
        "legal_point_event",
        """
        request_id uuid NOT NULL, kind text NOT NULL CHECK(kind IN ('reserve','dispatch','release','settle','unknown')),
        points int NOT NULL CHECK(points>=0), UNIQUE(request_id,kind)""",
        {"request_id": "legal_request"},
    )
    table(
        "legal_citation",
        """
        owner_id uuid NOT NULL, chain_id uuid NOT NULL, previous_id uuid,
        request_id uuid, metadata jsonb NOT NULL, state text NOT NULL,
        verified_at timestamptz, UNIQUE(chain_id,revision)""",
        {
            "owner_id": "case_member",
            "request_id": "legal_request",
            "previous_id": "legal_citation",
        },
    )
    op.execute("""
        CREATE INDEX legal_history ON legal_request(firm_id,case_id,owner_id,created_at DESC);
        CREATE INDEX legal_held ON legal_request(account_tag) WHERE held>0;
        CREATE UNIQUE INDEX legal_once ON legal_request(provider_ref) WHERE provider_ref IS NOT NULL;
        CREATE INDEX legal_sources ON legal_citation(firm_id,case_id,owner_id);
    """)


def downgrade():
    op.execute("""DO $$ BEGIN IF current_database() NOT LIKE 'caseaxis_test_%'
        THEN RAISE EXCEPTION '只允许回退隔离测试库'; END IF; END $$""")
    op.execute("DROP TABLE legal_citation,legal_point_event,legal_request")
