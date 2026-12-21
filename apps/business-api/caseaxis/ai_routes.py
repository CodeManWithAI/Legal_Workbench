"""仅在案件范围内查看任务进度。运维与付费检查不注册为网页接口。"""

import asyncio
import json
import logging
import os
import re
from contextlib import contextmanager

from fastapi import Request
from psycopg.types.json import Jsonb
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from . import auth
from .access import actor, as_id, membership
from .operations import fields, invalid
from .protocol import PREFIX, Context, Problem

BASE = PREFIX + "/cases/{case_id}/ai-runs"
ITEM = BASE + "/{run_id}"
PUSH_INTERVAL = 2
ACTIVE = {"PENDING", "QUEUED", "RUNNING", "RETRYING", "WAITING", "BLOCKED"}
STATES = ACTIVE | {"SUCCEEDED", "PARTIAL_SUCCESS", "CANCELLED", "FAILED"}
REASONS = {
    "BUDGET",
    "CAPACITY",
    "UNAVAILABLE",
    "REVOKED",
    "STALE",
    "PENDING_COST",
    "DEPENDENCY",
    "CANCELLED",
    "QUALITY",
    "TIMEOUT",
    "LIMIT",
    "CONFIG",
}
# 同一人日后重新加入案件时，旧任期的任务仍然不可见。
QUERY = """
    SELECT r.id,r.state,r.reason,r.revision,r.total,r.completed,r.failed,r.created_at,r.input_version
      FROM ai_run r JOIN case_member m
        ON m.firm_id=r.firm_id AND m.case_id=r.case_id AND m.id=r.member_id
      JOIN case_file c ON c.firm_id=m.firm_id AND c.id=m.case_id
     WHERE r.sample IS NOT NULL AND r.firm_id=:firm AND r.case_id=:cid AND r.actor_id=:mid AND r.member_id=:member
       AND m.active AND m.is_lead AND m.membership_id=:mid AND c.lead_id=:mid
       AND c.status='办理中' AND r.active AND r.expires_at>now()
"""


def isolated(rt):
    return rt.db.url.database.startswith("caseaxis_test_")


@contextmanager
def authorized(ctx, case_id, operation, *, writing=False):
    case = None
    try:
        scope = actor(ctx, writing=writing)
        case = membership(ctx, scope, case_id, lock=writing)
        if not case.manager or case.status != "办理中":
            raise Problem(404)
        if writing and not ctx.request.app.state.ai_fixtures:
            raise Problem(404)
        if ctx.request.query_params:
            invalid()
        yield dict(scope, cid=case.id, member=case.member_id)
    except Problem as exc:
        # 未通过成员校验时，不把猜测的案件号或运行号写入他人案件。
        who = getattr(ctx, "identity", None)
        if who is not None:
            ctx.db.execute(
                text("""INSERT INTO case_audit(firm_id,case_id,actor_account_id,actor_member_id,
                         actor_role,action,object_kind,request_id,outcome,reason_code,details)
                         VALUES (:firm,:cid,:uid,:mid,:role,'ai_reject','ai_run',
                                 :rid,'deny',:reason,:details)"""),
                {
                    "firm": who.firm_id,
                    "cid": case.id if case else None,
                    "uid": who.account_id,
                    "mid": who.membership_id,
                    "role": case.case_role if case else who.role,
                    "rid": ctx.rid,
                    "reason": exc.code or str(exc.status),
                    "details": Jsonb({"operation": operation}),
                },
            )
        raise


def snapshot(ctx, row):
    actions = []
    if (
        ctx.request.app.state.ai_fixtures
        and row.state in ACTIVE
        and row.input_version == 1
        and row.reason not in {"REVOKED", "STALE"}
    ):
        actions.append("cancel")
        if row.state == "BLOCKED" and row.reason not in {"PENDING_COST", "DEPENDENCY"}:
            actions.append("resume")
    return {
        "run_id": str(row.id),
        "revision": row.revision,
        "state": row.state if row.state in STATES else "UNKNOWN",
        "completed": row.completed,
        "failed": row.failed,
        "total": row.total,
        "reason": row.reason if row.reason in REASONS else None,
        "actions": actions,
        "can_view_cost": isolated(ctx.rt),
        "synthetic": True,
        "created_at": row.created_at.isoformat(),
    }


def listing(ctx, case_id):
    with authorized(ctx, case_id, "list") as params:
        # V0.4 数据库可能尚未启用任务表，案件概览仍可使用。
        if not ctx.db.scalar(text("SELECT to_regclass('public.ai_run') IS NOT NULL")):
            return {"items": [], "total": 0}
        rows = ctx.db.execute(text(QUERY + " ORDER BY r.created_at DESC,r.id DESC"), params)
        items = [snapshot(ctx, row) for row in rows]
        return {"items": items, "total": len(items)}


def find_run(ctx, params, run_id):
    row = ctx.db.execute(
        text(QUERY + " AND r.id=:run"), dict(params, run=as_id(run_id))
    ).one_or_none()
    if not row:
        # 既有订阅入口可回查业务进度，每帧都复核在任主办、收件、来源版本。
        if not ctx.db.scalar(text("SELECT to_regclass('public.parse_input') IS NOT NULL")):
            raise Problem(404)
        r = ctx.db.execute(
            text("""SELECT r.* FROM ai_run r JOIN parse_input p ON r.id=p.run_id
           JOIN intake_item i ON i.id=p.item_id AND i.file_version_id=p.file_version_id
           WHERE r.firm_id=:firm AND r.case_id=:cid AND r.actor_id=:mid AND r.member_id=:member
           AND r.id=:run AND r.active AND i.blocked_at IS NULL AND i.state='ACCEPTED'
           AND i.source_check='CHECKED' AND p.source_revision=(SELECT max(item_revision)
           FROM item_review WHERE item_id=i.id)"""),
            dict(params, run=as_id(run_id)),
        ).first()
        if not r:
            raise Problem(404)
        return dict(snapshot(ctx, r), synthetic=False, actions=[], can_view_cost=True)
    return snapshot(ctx, row)


def detail(ctx, case_id, run_id, operation="detail"):
    with authorized(ctx, case_id, operation) as params:
        return find_run(ctx, params, run_id)


def usage(ctx, case_id):
    with authorized(ctx, case_id, "usage") as params:
        if not isolated(ctx.rt) or ctx.db.scalar(text(QUERY + " LIMIT 1"), params) is None:
            raise Problem(404)
        from . import ai

        return ai.usage(ctx.db, params["firm"], params["cid"], params["member"])


def command(ctx, case_id, operation, body, run_id=None):
    with authorized(ctx, case_id, operation, writing=True) as params:
        from . import ai

        key = as_id(ctx.request.headers.get("Idempotency-Key"), 400)
        scope = {k: params[k] for k in ("firm", "uid", "mid")}
        cid = params["cid"]
        # 业务拒绝时回滚本次变更，再由 authorized 在外层事务留痕。
        with ctx.db.begin_nested():
            if operation == "submit":
                fields(body, ("sample", "version"))
                if (
                    body["sample"] not in ("single", "six", "pools", "blocked")
                    or type(body["version"]) is not int
                    or body["version"] != 1
                ):
                    invalid()
                receipt = ai.submit(ctx.db, scope, cid, body["sample"], 1, key, ctx.rid)
                ctx.success_status = 202
            else:
                fields(body, ())
                find_run(ctx, params, run_id)
                match = re.fullmatch(r'"([0-9]{1,18})"', ctx.request.headers.get("If-Match", ""))
                if not match:
                    raise Problem(412)
                # 先比对幂等键再判断版本，旧 If-Match 允许查回原回执。
                receipt = ai.control(
                    ctx.db, scope, cid, as_id(run_id), operation, int(match[1]), key, ctx.rid
                )
            auth.touch(ctx)
        return {k: receipt[k] for k in ("run_id", "revision", "state")}


def latest(request, case_id, run_id):
    """每帧单独鉴权，释放连接后才向客户端发送或等待。"""
    rt = request.app.state.runtime
    with rt.db.begin() as db:
        try:
            return detail(Context(rt, request, db), case_id, run_id, "events")
        except Problem as exc:
            if exc.status in (401, 403, 404):
                return None
            raise


async def progress(request, case_id, run_id, after, rid):
    while not await request.is_disconnected():
        try:
            data = await run_in_threadpool(latest, request, case_id, run_id)
        except Exception as exc:  # noqa: BLE001 流已建立，关闭后客户端只读回查
            # 关闭流后客户端仅重查快照，不回传异常内容。
            logging.getLogger("caseaxis").error("进度查询中断 %s %s", rid, type(exc).__name__)
            return
        if data is None:
            yield "event: access-ended\ndata: {}\n\n"
            return
        seq = data["revision"]
        if seq != after:
            kind = "progress" if after is None or seq == after + 1 else "reset"
            yield f"id: {seq}\nevent: {kind}\ndata: {json.dumps(data)}\n\n"
            after = seq
        else:
            yield ": keep-alive\n\n"
        await asyncio.sleep(PUSH_INTERVAL)


def events(ctx, case_id, run_id):
    detail(ctx, case_id, run_id, "events")
    cursor = ctx.request.headers.get("Last-Event-ID")
    if cursor is not None and not re.fullmatch("[0-9]{1,18}", cursor):
        raise Problem(400)
    return StreamingResponse(
        progress(
            ctx.request, case_id, run_id, int(cursor) if cursor is not None else None, ctx.rid
        ),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


def register(app, execute):
    app.state.ai_fixtures = (
        isolated(app.state.runtime) and os.environ.get("CASEAXIS_AI_FIXTURES") == "1"
    )

    if app.state.ai_fixtures:

        @app.post(BASE)
        def submit_sample(request: Request, case_id: str, body: dict):
            return execute(request, command, case_id, "submit", body)

    @app.get(BASE)
    def list_runs(request: Request, case_id: str):
        return execute(request, listing, case_id)

    @app.get(ITEM)
    def get_run(request: Request, case_id: str, run_id: str):
        return execute(request, detail, case_id, run_id)

    @app.get(ITEM + "/events")
    def stream_run(request: Request, case_id: str, run_id: str):
        return execute(request, events, case_id, run_id)

    @app.post(ITEM + "/cancel")
    def cancel_run(request: Request, case_id: str, run_id: str, body: dict):
        return execute(request, command, case_id, "cancel", body, run_id)

    @app.post(ITEM + "/resume")
    def resume_run(request: Request, case_id: str, run_id: str, body: dict):
        return execute(request, command, case_id, "resume", body, run_id)

    @app.get(PREFIX + "/cases/{case_id}/ai-usage")
    def run_usage(request: Request, case_id: str):
        return execute(request, usage, case_id)
