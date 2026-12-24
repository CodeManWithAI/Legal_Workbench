import json
from datetime import datetime
from uuid import UUID

from cryptography.fernet import InvalidToken
from sqlalchemy import text

from .access import IN_TRASH, actor
from .auth import touch
from .protocol import Problem

MEMBER_SCOPE = """
    FROM case_file c
    JOIN case_member m ON m.case_id=c.id AND m.firm_id=c.firm_id AND m.active
    JOIN firm_member viewer ON viewer.id=m.membership_id AND viewer.firm_id=m.firm_id AND viewer.active
    JOIN firm_member lead ON lead.id=c.lead_id AND lead.firm_id=c.firm_id
    JOIN account owner ON owner.id=lead.account_id
    WHERE c.firm_id=:firm AND m.membership_id=:mid AND viewer.account_id=:uid
"""
SCOPE = MEMBER_SCOPE + " AND NOT " + IN_TRASH
TRASH_SCOPE = MEMBER_SCOPE + """ AND m.is_lead AND viewer.can_lead
    AND c.lead_id=m.membership_id AND c.status='办理中' AND """ + IN_TRASH
SELECT = """
    SELECT c.id,c.case_no,c.title,c.case_type,c.stage,c.status,c.lead_id,
           owner.display_name AS lead_name,c.cause,c.represented_party,c.revision,
           c.created_at,c.goal,m.case_role, m.is_lead AND c.lead_id=m.membership_id AND viewer.can_lead AND c.status='办理中' AS is_lead
"""


def view(row):
    item = dict(row)
    item["created_at"] = row.created_at.isoformat()
    lead = item.pop("is_lead")
    return {
        **item,
        "id": str(row.id),
        "lead_id": str(row.lead_id),
        "permission": "主办 · 管理" if lead else "成员 · 只读",
        "actions": ["view", "edit", "manage", "handover"] if lead else ["view"],
    }


def scope(ctx):
    return actor(ctx)


def detail(ctx, case_id):
    params = scope(ctx)
    try:
        params["id"] = UUID(case_id)
    except ValueError:
        raise Problem(404) from None
    row = ctx.db.execute(text(SELECT + SCOPE + " AND c.id=:id"), params).mappings().first()
    if not row:
        raise Problem(404)
    touch(ctx)
    result = view(row)
    if row.is_lead:
        from .case_profiles import detail as profile_detail
        result.update(profile_detail(ctx, row.id))
    if not row.is_lead and ctx.db.scalar(
        text("""SELECT EXISTS(SELECT 1 FROM case_grant g
        JOIN case_member m ON m.id=g.grantee_id WHERE m.active AND m.membership_id=:mid
        AND g.firm_id=:firm AND g.case_id=:id AND g.action='read_original' AND g.state='active'
        AND g.valid_from<=now() AND g.valid_until>now())"""),
        params,
    ):
        result["actions"].append("library")
    return result


def listing(ctx, status, case_type, q, cursor, limit, trash=False):
    params = scope(ctx)
    sql = TRASH_SCOPE if trash else SCOPE
    if status:
        sql += " AND c.status=:status"
        params["status"] = status
    if case_type:
        sql += " AND c.case_type=:type"
        params["type"] = case_type
    if q:
        sql += " AND (strpos(lower(c.title),lower(:q))>0 OR strpos(lower(c.case_no),lower(:q))>0)"
        params["q"] = q
    signature = json.dumps({**params, "trash": trash}, default=str, sort_keys=True)
    total = ctx.db.scalar(text("SELECT count(*) " + sql), params)
    if cursor:
        try:
            bound, when, last = json.loads(ctx.rt.cipher.decrypt(cursor.encode(), ttl=43200))
            if bound != signature:
                raise Problem(400)
            params.update(when=datetime.fromisoformat(when), last=UUID(last))
        except (InvalidToken, ValueError, TypeError, AttributeError):
            raise Problem(400) from None
        sql += " AND (c.created_at,c.id)<(:when,:last)"
    sql = SELECT + sql + " ORDER BY c.created_at DESC,c.id DESC LIMIT :count"
    rows = ctx.db.execute(text(sql), dict(params, count=limit + 1)).mappings().all()
    next_cursor = None
    if len(rows) > limit:
        end = rows[limit - 1]
        token = json.dumps([signature, end.created_at.isoformat(), str(end.id)])
        next_cursor = ctx.rt.cipher.encrypt(token.encode()).decode()
    touch(ctx)
    items = [view(row) for row in rows[:limit]]
    if trash:
        for item in items:
            item.update(actions=["restore"], status="回收站", permission="主办 · 可恢复")
    return {
        "items": items,
        "total": total,
        "next_cursor": next_cursor,
    }
