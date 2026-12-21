"""所有案件读写都从服务器会话取得当前律所和身份。"""

from uuid import UUID

from sqlalchemy import text

from . import auth
from .protocol import Problem

# 案件命令在同一行锁内递增版本并追加审计。按版本取最后一次成功决定，
# 以免拒绝记录、后台记录或服务器时钟变化影响回收状态。外层案件别名为 c。
IN_TRASH = """COALESCE((
    SELECT h.action='case_trash' FROM case_audit h
    WHERE h.firm_id=c.firm_id AND h.case_id=c.id AND h.outcome='ok'
      AND h.action IN ('case_trash','case_restore')
    ORDER BY (h.details->>'after')::integer DESC LIMIT 1
),false)"""


def as_id(value, status=404):
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        raise Problem(status) from None


def actor(ctx, *, writing=False):
    auth.session(ctx)
    if writing:
        auth.csrf(ctx, ctx.record["csrf"])
    row = ctx.identity
    return {"firm": row.firm_id, "mid": row.membership_id, "uid": row.account_id}


def membership(ctx, scope, case_id, *, lock=False, allow_trash=False):
    params = dict(scope, cid=as_id(case_id))
    if lock:
        # 先锁定案件，再以新的语句快照核查成员和授权。
        found = ctx.db.scalar(
            text("""SELECT c.id FROM case_file c
          JOIN case_member m ON m.case_id=c.id AND m.firm_id=c.firm_id
          WHERE c.id=:cid AND c.firm_id=:firm AND m.membership_id=:mid AND m.active
          FOR NO KEY UPDATE OF c"""),
            params,
        )
        if not found:
            raise Problem(404)
    case = ctx.db.execute(
        text(f"""SELECT c.id,c.status,c.revision,m.id AS member_id,{IN_TRASH} AS trashed,
              m.case_role,m.is_lead AND f.can_lead AND c.lead_id=f.id AS manager
          FROM case_file c JOIN case_member m ON m.case_id=c.id AND m.firm_id=c.firm_id
          JOIN firm_member f ON f.id=m.membership_id AND f.firm_id=m.firm_id
          WHERE c.id=:cid AND c.firm_id=:firm AND f.account_id=:uid
            AND f.id=:mid AND f.active AND m.active"""),
        params,
    ).one_or_none()
    if not case or (case.trashed and not (allow_trash and case.manager)):
        raise Problem(404)
    return case


def manage(case):
    if not case.manager:
        raise Problem(403, "DENIED")
    if case.status != "办理中":
        raise Problem(409, "STATE_CONFLICT")
