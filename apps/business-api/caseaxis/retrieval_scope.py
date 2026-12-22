"""同一资格查询供构建与检索复用。即使旧索引未清理也不扩大召回范围。"""

from sqlalchemy import text

from .access import as_id
from .organization import WORK
from .protocol import Problem

SCOPE = """
SELECT u.id,u.payload,u.items[1] AS item,u.anchor_id,i.file_version_id,
       u.revision,u.chain_id,p.severity,
       CASE WHEN m.id IS NOT NULL THEN 'formal' ELSE 'review' END AS layer
FROM intake_item i
JOIN intake_submission b ON b.id=i.submission_id AND b.state='submitted'
JOIN file_version f ON f.id=i.file_version_id AND f.sha256=i.sha256 AND f.size_bytes=i.size_bytes
JOIN object_asset a ON a.file_version_id=f.id AND a.scan_state='ACCEPTED'
JOIN source_anchor s ON s.item_id=i.id AND s.file_version_id=i.file_version_id
JOIN content_unit_version u ON u.anchor_id=s.id AND u.items=ARRAY[i.id]
LEFT JOIN parse_review p ON p.unit_id=u.id
LEFT JOIN work_unit w ON w.id=p.work_id
LEFT JOIN LATERAL (
    SELECT v.id FROM material_version v JOIN material_part x ON x.material_version_id=v.id
    WHERE x.unit_version_id=u.id AND v.state='已纳入' AND v.items=u.items
    AND NOT EXISTS (SELECT 1 FROM material_version z WHERE z.chain_id=v.chain_id AND z.revision>v.revision)
    AND NOT EXISTS (SELECT 1 FROM org_impact h WHERE h.target_id=v.id)
) m ON true
WHERE i.firm_id=:firm AND i.case_id=:cid AND i.id=ANY(CAST(:docs AS uuid[]))
AND i.state='ACCEPTED' AND i.blocked_at IS NULL AND i.source_check='CHECKED'
AND u.firm_id=i.firm_id AND u.case_id=i.case_id
AND u.payload->>'file_version_id'=i.file_version_id::text
AND length(trim(u.payload->>'quote'))>0
AND NOT EXISTS (SELECT 1 FROM org_impact h WHERE h.target_id=u.id)
AND NOT EXISTS (SELECT 1 FROM content_unit_version z WHERE z.chain_id=u.chain_id AND z.revision>u.revision)
AND (u.payload->>'run_id' IS NULL OR EXISTS (
   SELECT 1 FROM parse_input pi JOIN ai_run r ON r.id=pi.run_id
   WHERE pi.item_id=i.id AND pi.run_id::text=u.payload->>'run_id'
     AND pi.source_revision=(SELECT max(item_revision) FROM item_review WHERE item_id=i.id)
     AND r.state IN ('SUCCEEDED','PARTIAL_SUCCESS')
     AND NOT EXISTS (SELECT 1 FROM parse_input newer WHERE newer.previous_id=pi.run_id)))
AND (
 (m.id IS NOT NULL AND u.payload->>'quality'='清晰' AND u.payload->>'source'<>'AUTO')
 OR (m.id IS NULL AND (
    (u.payload->>'source'='AUTO' AND p.state NOT IN ('ACCEPT','REJECT')
       AND w.accepted_result_id=p.result_id AND p.severity<>'BLOCK')
    OR (u.payload->>'source'<>'AUTO' AND NOT EXISTS (
        SELECT 1 FROM review_revision decision WHERE decision.deps @> ARRAY[u.id]
         AND decision.state IN ('退回','驳回','纳入')))
 )))
"""


def enabled(db):
    return bool(db.scalar(text("SELECT to_regclass('public.retrieval_window') IS NOT NULL")))


def documents(op, review=False):
    if not enabled(op.db):
        raise Problem(503)
    docs = [
        as_id(k)
        for k, actions in op.rights.items()
        if not review or set(actions).intersection(WORK)
    ]
    if review and not docs:
        raise Problem(403, "DENIED")
    return docs


def scope(op, review):
    docs = documents(op, review)
    layer = "review" if review else "formal"
    return {str(r.id): r for r in op.query(SCOPE, docs=docs) if r.layer == layer}
