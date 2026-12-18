"""仅供本机受控操作和测试使用，不注册 HTTP 路由。"""

from uuid import uuid4

from caseaxis import auth
from caseaxis.credentials import hasher, matches
from caseaxis.protocol import Problem, audit
from sqlalchemy import text


def revoke(db, key, reason):
    row = db.execute(
        text("""SELECT a.id AS account_id,m.id AS membership_id FROM account a
        JOIN firm_member m ON m.account_id=a.id JOIN credential c ON c.account_id=a.id
        WHERE a.login_key=:key FOR UPDATE OF c"""),
        dict(key=key),
    ).one()
    if reason == "membership":
        db.execute(
            text("UPDATE firm_member SET active=false WHERE id=:m"), dict(m=row.membership_id)
        )
    elif reason in ("disable", "forced"):
        db.execute(
            text("""UPDATE account SET session_epoch=session_epoch+1,active=active AND :keep
                       WHERE id=:uid"""),
            dict(keep=reason == "forced", uid=row.account_id),
        )
    else:
        raise ValueError("未知操作")
    rid = uuid4()
    audit(db, rid, "revoke", reason, row, True)
    return rid


def change_password(ctx, password, replacement):
    """需在管理员事务中调用，当前设备再次证明身份。"""
    auth.session(ctx)
    row = ctx.identity
    auth.csrf(ctx, ctx.record["csrf"])
    auth.limited(ctx, row)
    if not 12 <= len(replacement) <= 512:
        raise Problem(400)
    if not matches(row.password_hash, password):
        auth.failure(ctx, row, "change_password")
    ctx.db.execute(
        text("""UPDATE credential SET password_hash=:digest,version=version+1,
        failures=0,locked_until=NULL WHERE account_id=:id"""),
        dict(id=row.account_id, digest=hasher.hash(replacement)),
    )
    auth.remove(ctx, ctx.session_key, ctx.record)
    audit(ctx.db, ctx.rid, "revoke", "password_changed", row, True)
    return auth.issue(ctx, auth.identify(ctx, "a.id=:id", id=row.account_id))
