"""只在已提交预留之后调度。缺失可核查回执时保留预留。"""

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from . import legal_policy as policy
from . import pkulaw
from .intake_access import Transfer
from .legal import event, lookup, receipt, scoped, update, valid
from .operations import Operation, digest
from .protocol import Problem

STATES = {
    "success": "成功",
    "partial": "有部分结果",
    "empty": "无命中",
    "limited": "限流",
    "denied": "无权",
    "failed": "服务失败",
    "unknown": "调用结果未知",
}


def authorize(ctx, rid, args, params):
    op = scoped(Operation(ctx, "legal_dispatch", {}), True)
    if rid is None:
        bound = policy.binding(op)
        if bound.tag != params or not bound.token:
            raise Problem(403, "DENIED")
    else:
        row = lookup(op, rid)
        if (
            not row.held
            or op.query(
                "SELECT 1 FROM legal_point_event WHERE request_id=:r AND kind='dispatch'", r=rid
            ).scalar()
        ):
            return receipt(row)
        bound = valid(op, row, args, params)
        if not bound:
            event(op, row, "release")
            return receipt(update(op, row, "已取消", "发送前授权或赠分发生变化，未调用。"))
        event(op, row, "dispatch")
    return Transfer(bound)


def settle(rt, rid, result):
    """仅供服务端适配器对已验证且能关联请求的回执结算。无客户端写入口。"""
    status = STATES.get(result.get("status"), "调用结果未知")
    with rt.db.begin() as db:
        row = db.execute(
            text("SELECT * FROM legal_request WHERE id=:r FOR UPDATE"), {"r": rid}
        ).one()
        if not row.held:
            return
        sent = db.scalar(
            text("SELECT 1 FROM legal_point_event WHERE request_id=:r AND kind='dispatch'"),
            {"r": rid},
        )
        kind, spent, ref = "unknown", None, None
        state, reason = "待对账", status + "，尚未核实扣分，已保留额度。"
        proof = result.get("receipt")
        if not sent:
            kind, spent, state, reason = "release", 0, "已取消", "未发出，已释放预留。"
        elif (
            isinstance(proof, dict)
            and proof.get("request_id") == str(row.id)
            and isinstance(proof.get("id"), str)
            and proof["id"].strip()
            and all(type(proof.get(k)) is int for k in ("gift", "cash", "purchased"))
            and proof["cash"] == proof["purchased"] == 0
            and 0 <= proof["gift"] <= row.held
        ):
            spent = proof["gift"]
            ref = digest([row.account_tag, proof["id"]])
            kind = "settle" if spent else "release"
            state, reason = status, "已核对赠分扣减，未使用购买积分或现金。"
        try:
            with db.begin_nested():
                db.execute(
                    text("""UPDATE legal_request SET state=:state,reason=:reason,spent=:spent,
                  held=:held,provider_ref=:ref,revision=revision+1,
                  settled_at=CASE WHEN :done THEN clock_timestamp() END WHERE id=:r"""),
                    {
                        "state": state,
                        "reason": reason,
                        "spent": spent,
                        "held": row.held if spent is None else 0,
                        "done": spent is not None,
                        "ref": ref,
                        "r": rid,
                    },
                )
                db.execute(
                    text("""INSERT INTO legal_point_event(firm_id,case_id,request_id,kind,points)
                    VALUES(:f,:c,:r,:k,:p) ON CONFLICT(request_id,kind) DO NOTHING"""),
                    {
                        "f": row.firm_id,
                        "c": row.case_id,
                        "r": rid,
                        "k": kind,
                        "p": spent if kind == "settle" else row.held,
                    },
                )
        except IntegrityError as err:
            if getattr(err.orig, "sqlstate", None) != "23505":
                raise
            # 重复的供应商回执不能释放第二笔预留。


def present(ctx, rid, args, tag, result):
    op = scoped(Operation(ctx, "legal_result", {}))
    if policy.binding(op).tag != tag:
        raise Problem(403, "DENIED")
    if rid is None:
        if args == "prices":
            return result or {"rates": {}, "reason": "查价服务异常，未执行检索。"}
        total = result.get("total")
        return {
            "total": total,
            "reason": "账户总额不能证明仅扣赠分。" if total is not None else "无法核实账户余额。",
        }
    row = lookup(op, rid)
    if row.session_tag != digest(ctx.sid) or row.case_revision != op.case.revision:
        return receipt(row)
    return receipt(row, policy.filter_items(result.get("items", []), args))


def dispatch(request, execute, rid, args, params):
    rt = request.app.state.runtime
    ready = execute(request, authorize, rid, args, params)
    if not isinstance(ready, Transfer):
        if rid and ready.status_code >= 400:
            settle(rt, rid, {})
        return ready
    bound = ready.perform
    try:
        if rid:
            outcome = pkulaw.invoke(bound.token, params)
        elif args == "prices":
            outcome = pkulaw.price_report(bound.token)
        else:
            outcome = pkulaw.balance(bound.token)
    except Exception:  # noqa: BLE001 外部异常可能含敏感信息，不记录正文
        outcome = {"status": "unknown"} if rid else {}
    if rid:
        settle(rt, rid, outcome)
    return execute(request, present, rid, args, bound.tag, outcome)
