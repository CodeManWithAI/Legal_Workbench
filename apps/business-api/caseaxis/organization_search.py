"""只在本案已授权的原件和当前版本内做 PostgreSQL 字面检索。"""

from .access import as_id
from .organization import TABLES

FILTERS = {
    "batch": ("submission_no",),
    "source": ("source_type", "provider_org", "provider_name"),
    "date": ("received_at",),
    "person": ("speaker", "subject"),
    "type": ("category", "detected_type"),
    "tag": ("tags",),
    "quality": ("quality",),
    "state": ("state", "source_check"),
}
TEXT_FIELDS = (
    "original_name",
    "receipt_no",
    "title",
    "category",
    "notes",
    "source_type",
    "provider_name",
    "provider_org",
    "quote",
    "speaker",
    "subject",
    "tags",
    "question",
    "statement",
    "context",
    "purpose",
    "submission_no",
)

# 表名和字段名仅由服务端常量生成。授权、正反依据完整性由 Workspace.load 统一裁剪。
_VERSIONS = " UNION ALL ".join(
    f"""SELECT id, items, deps, created_at, revision, '{kind}' AS kind,
        payload || jsonb_build_object('state', CASE
            WHEN id=ANY(CAST(:reopened AS uuid[])) THEN '重新核查' ELSE state END) AS fields
        FROM {table} WHERE firm_id=:firm AND case_id=:cid
        AND id=ANY(CAST(:visible AS uuid[]))"""
    for kind, table in TABLES.items()
)

_SCOPE = f"""
WITH docs AS (
    SELECT i.id, i.received_at AS created_at,
        jsonb_build_object(
            'original_name',i.original_name,'receipt_no',i.receipt_no,'submission_no',b.submission_no,
            'source_type',i.source_type,'provider_org',i.provider_org,'provider_name',i.provider_name,
            'received_at',i.received_at,'category',i.category,'detected_type',v.detected_type,
            'notes',i.notes,'source_check',i.source_check) AS fields
    FROM intake_item i JOIN intake_submission b ON b.id=i.submission_id
    JOIN file_version v ON v.id=i.file_version_id
    WHERE i.firm_id=:firm AND i.case_id=:cid AND i.id=ANY(CAST(:docs AS uuid[]))
        AND i.state='ACCEPTED' AND i.blocked_at IS NULL AND b.state='submitted'
), versions AS ({_VERSIONS})
"""

# 每个目标按原件、可见关联版本和原文片段展开，再按目标分组。
# 不同筛选条件可分别命中同一条目的不同片段，原件和总数不会重复。
_ITEMS = """
SELECT d.id, d.created_at, 0 AS revision, d.fields FROM docs d
UNION ALL
SELECT d.id, d.created_at, 0, v.fields FROM docs d JOIN versions v ON d.id=ANY(v.items)
"""
_RECORDS = """
SELECT t.id,t.created_at,t.revision,f.fields
FROM versions t
CROSS JOIN LATERAL (
    SELECT t.fields
    UNION ALL SELECT d.fields FROM docs d WHERE d.id=ANY(t.items)
    UNION ALL SELECT v.fields FROM versions v WHERE v.id=ANY(t.deps)
        OR (t.kind='entry' AND v.kind='use' AND v.fields->>'entry'=CAST(t.id AS text))
) f
WHERE t.kind=:kind AND t.fields->>'state'<>'已撤销'
"""


def _match(columns, parameter):
    values = ", ".join(f"value->>'{col}'" for col in columns)
    return f"bool_or(strpos(lower(concat_ws(' ', {values})), lower(:{parameter})) > 0)"


def admitted_units(op):
    """仅用于原件检索。命中已核定且当前纳入的文字不授予复核区读取权限。"""
    return (
        op.query(
            """SELECT DISTINCT u.id FROM material_version m
        JOIN material_part p ON p.material_version_id=m.id
        JOIN content_unit_version u ON u.id=p.unit_version_id
        WHERE m.firm_id=:firm AND m.case_id=:cid AND m.state='已纳入'
        AND u.firm_id=m.firm_id AND u.case_id=m.case_id AND u.items=m.items
        AND u.items <@ CAST(:checked AS uuid[]) AND cardinality(u.items)=1
        AND u.payload->>'quality'='清晰' AND u.payload->>'source'<>'AUTO'
        AND u.payload->>'run_id' IS NOT NULL
        AND NOT EXISTS(SELECT 1 FROM material_version n
            WHERE n.chain_id=m.chain_id AND n.revision>m.revision)
        AND NOT EXISTS(SELECT 1 FROM content_unit_version n
            WHERE n.chain_id=u.chain_id AND n.revision>u.revision)
        AND NOT EXISTS(SELECT 1 FROM org_impact o WHERE o.target_id IN (u.id,m.id))""",
            checked=[as_id(k) for k, d in op.docs.items() if d["source_check"] == "CHECKED"],
        )
        .scalars()
        .all()
    )


def search_page(op, view, keyword, filters, limit, start):
    targets = _ITEMS if view == "items" else _RECORDS
    included = {
        uid
        for material in op.rows.values()
        if material["kind"] == "material" and material["current"] and not material["impact"]
        for uid in material["units"]
    }
    current = [
        r
        for r in op.rows.values()
        if r["current"]
        and not (r["impact"] and r["kind"] in ("entry", "use"))
        and (
            r["kind"] != "unit"
            or not (r.get("run_id") or r.get("source") in ("AUTO", "SUPPLEMENT"))
            or (r["id"] in included and r.get("quality") == "清晰" and not r["impact"])
        )
    ]
    predicates = [_match(TEXT_FIELDS, "keyword")] if keyword else []
    params = {}
    for name, columns in FILTERS.items():
        if filters.get(name):
            predicates.append(_match(columns, name))
            params[name] = filters[name]
    matching = " AND ".join(predicates) or "TRUE"
    sql = (
        _SCOPE
        + f""", targets AS ({targets})
    SELECT t.id, count(*) OVER () AS total
    FROM targets t
    CROSS JOIN LATERAL (
        SELECT t.fields AS value
        UNION ALL SELECT * FROM jsonb_array_elements(t.fields->'parts')
        UNION ALL SELECT * FROM jsonb_array_elements(t.fields->'groups')
    ) fragments
    GROUP BY t.id,t.created_at,t.revision
    HAVING {matching}
    ORDER BY t.created_at DESC,t.revision DESC,t.id
    LIMIT :size OFFSET :start"""
    )
    page = op.query(
        sql,
        docs=[as_id(k) for k in op.docs],
        visible=[as_id(r["id"]) for r in current] + (admitted_units(op) if view == "items" else []),
        reopened=[as_id(r["id"]) for r in current if "prior_state" in r],
        kind="entry" if view == "entries" else "issue",
        keyword=keyword,
        size=limit,
        start=start,
        **params,
    ).all()
    source = op.docs if view == "items" else op.rows
    return [source[str(row.id)] for row in page], page[0].total if page else 0
