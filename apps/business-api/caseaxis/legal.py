"""法律检索的案件边界。提交预留后执行外部调用，返回前再次鉴权。"""

from datetime import UTC, datetime

from fastapi import Request

from . import legal_citations
from . import legal_policy as policy
from .access import actor, as_id, manage, membership
from .intake_access import Transfer
from .operations import Operation, digest, fields, invalid
from .protocol import PREFIX, Problem

OWN = "firm_id=:firm AND case_id=:cid AND owner_id=:viewer"


def scoped(op, write=False):
    ctx = op.ctx
    case = ctx.request.path_params["case_id"]
    if write:
        op.bind(case)
    else:
        op.scope = actor(ctx)
        op.case = membership(ctx, op.scope, case, lock=True)
        manage(op.case)
        op.target = op.cid = op.case.id
    op.viewer = op.scope["viewer"] = op.case.member_id
    op.kind = "legal"
    if not op.query("SELECT to_regclass('legal_request')").scalar():
        raise Problem(404)
    return op


def lookup(op, rid):
    row = op.query(
        f"SELECT * FROM legal_request WHERE {OWN} AND id=:rid FOR UPDATE", rid=as_id(rid)
    ).one_or_none()
    if not row:
        raise Problem(404)
    return row


def receipt(row, items=None):
    expired = row.state == "待确认" and row.expires_at <= datetime.now(UTC)
    return {
        "id": str(row.id),
        "kind": row.kind,
        "state": "已失效" if expired else row.state,
        "reason": "预览已过期，未调用。请重新预览。" if expired else row.reason,
        "tool": row.tool,
        "held": row.held,
        "spent": row.spent,
        "price": row.price,
        "limit": row.cap,
        "created_at": row.created_at.isoformat(),
        "gift_expires_at": row.gift_expires_at.isoformat() if row.gift_expires_at else None,
        "items": items or [],
    }


def status(op):
    bound = policy.binding(op)
    rows = op.query(
        f"SELECT * FROM legal_request WHERE {OWN} ORDER BY (held > 0) DESC, created_at DESC LIMIT 50"
    )
    return {
        "state": bound.state,
        "reason": bound.reason,
        "configured": bool(bound.token),
        "topics": policy.TOPICS,
        "regions": policy.REGIONS,
        "citations": legal_citations.list_citations(op),
        "receipts": [receipt(r) for r in rows],
    }


def fingerprint(bound, q):
    return (
        digest(
            [
                bound.tag,
                q.account,
                q.version,
                q.price,
                q.gifts,
                q.purchased,
                q.expires.isoformat(),
                q.case_limit,
                q.enforced,
            ]
        )
        if q
        else ""
    )


def preview(op, b, old):
    query, params = policy.prepare(b)
    if old:
        row = lookup(op, old["id"])
    else:
        bound = policy.binding(op)
        state, reason, q, available = policy.check_quote(op, bound, params, b["limit"])
        row = op.query(
            """INSERT INTO legal_request(firm_id,case_id,owner_id,case_revision,
            session_tag,account_tag,kind,tool,params_hash,quote_hash,cap,price,expires_at,
            gift_expires_at,available,state,reason) VALUES(:firm,:cid,:viewer,:rev,:session,
            :account,:kind,:tool,:params,:quote,:cap,:price,clock_timestamp()+interval '5 minutes',
            :expires,:available,:state,:reason) RETURNING *""",
            rev=op.case.revision,
            session=digest(op.ctx.sid),
            account=digest(q.account) if q else "",
            kind=b["kind"],
            tool=params["tool"],
            params=digest([b, params]),
            quote=fingerprint(bound, q),
            cap=b["limit"],
            price=q.price if q else None,
            expires=q.expires if q else None,
            available=available,
            state=state,
            reason=reason,
        ).one()
    summary = receipt(row)
    return {
        **summary,
        **params,
        "query": query,
        "expires_at": row.expires_at.isoformat(),
        "can_send": summary["state"] == "待确认"
        and row.session_tag == digest(op.ctx.sid)
        and row.case_revision == op.case.revision,
        "available": row.available,
    }


def update(op, row, state, reason, held=0):
    return op.query(
        """UPDATE legal_request SET state=:state,reason=:reason,held=:held,
        confirmed_at=CASE WHEN :held>0 THEN clock_timestamp() ELSE confirmed_at END,
        revision=revision+1 WHERE id=:rid RETURNING *""",
        rid=row.id,
        state=state,
        reason=reason,
        held=held,
    ).one()


def valid(op, row, b, params):
    if (
        row.session_tag != digest(op.ctx.sid)
        or row.case_revision != op.case.revision
        or row.params_hash != digest([b, params])
        or row.expires_at <= datetime.now(UTC)
    ):
        return None
    bound = policy.binding(op)
    state, _, q, available = policy.check_quote(op, bound, params, b["limit"], row.id)
    if state == "待确认" and available == row.available and fingerprint(bound, q) == row.quote_hash:
        return bound
    return None


def event(op, row, kind):
    op.query(
        """INSERT INTO legal_point_event(firm_id,case_id,request_id,kind,points)
        VALUES(:firm,:cid,:rid,:kind,:points)""",
        rid=row.id,
        kind=kind,
        points=row.held,
    )


def confirm(op, b):
    fields(b, ["preview_id", "confirmed"], ["kind", "topic", "as_of", "region", "level", "limit"])
    if b["confirmed"] is not True:
        invalid()
    row = lookup(op, b["preview_id"])
    if row.state != "待确认":
        return receipt(row)
    args = {k: v for k, v in b.items() if k not in ("confirmed", "preview_id")}
    _, params = policy.prepare(args)
    if not valid(op, row, args, params):
        return receipt(update(op, row, "已失效", "授权、条件或赠分已变化，请重新预览。"))
    row = update(op, row, "待对账", "已预留，扣减未确认，请勿重发。", row.price)
    event(op, row, "reserve")
    op.meta.update(tool=row.tool, held=row.held)
    return Transfer((row.id, args, params))


def serve(ctx, action, b):
    op = Operation(ctx, "legal_" + action, b)
    try:
        with ctx.db.begin_nested():
            scoped(op, ctx.request.method == "POST")
            if action == "status":
                return status(op)
            if action == "receipt":
                return receipt(lookup(op, ctx.request.path_params["id"]))
            old = op.replay()
            if action == "preview":
                result = preview(op, b, old)
            elif action == "citations":
                if old:
                    return next(
                        x for x in legal_citations.list_citations(op) if x["id"] == old["id"]
                    )
                result = legal_citations.save(op, b)
            elif action in ("balance", "prices"):
                fields(b, [])
                bound = policy.binding(op)
                if not bound.token or old is not None:
                    if action == "prices":
                        return {"rates": {}, "reason": "未授权或本次查价已处理。"}
                    return {"total": None, "reason": "未授权或本次余额查询已处理。"}
                result = Transfer((None, action, bound.tag))
            elif old:
                return receipt(lookup(op, old["id"]))
            elif action == "cancel":
                fields(b, ["preview_id"])
                row = lookup(op, b["preview_id"])
                if not row.confirmed_at:
                    row = update(op, row, "已取消", "未调用外部检索。")
                result = receipt(row)
            else:
                result = confirm(op, b)
            if old is None:
                key = result.perform[0] if isinstance(result, Transfer) else result["id"]
                op.record({"id": str(key)} if key else {})
            return result
    except Problem as err:
        if hasattr(ctx, "identity"):
            op.record(error=err)
        raise


def register(app, execute):
    base = PREFIX + "/cases/{case_id}/legal/"

    def endpoint(action):
        def post(request: Request, body: dict):
            answer = execute(request, serve, action, body)
            if isinstance(answer, Transfer):
                from .legal_dispatch import dispatch

                return dispatch(request, execute, *answer.perform)
            return answer

        return post

    for name in ("preview", "citations", "balance", "prices", "confirm", "cancel"):
        app.add_api_route(base + name, endpoint(name), methods=["POST"], name="legal_" + name)

    @app.get(base + "status")
    def legal_status(request: Request):
        return execute(request, serve, "status", {})

    @app.get(base + "receipts/{id}")
    def legal_receipt(request: Request):
        return execute(request, serve, "receipt", {})
