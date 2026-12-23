"""只有隔离环境显式授权才注册演练入口。"""

import re

from fastapi import Request
from sqlalchemy import text

from . import agent_flow as flow
from . import agent_registry as reg
from . import ai, ai_routes, auth
from .access import as_id
from .operations import digest, fields
from .protocol import PREFIX, Problem


def available(ctx):
    return bool(
        ctx.request.app.state.ai_fixtures
        and flow.enabled(ctx.rt.db.url.database)
        and ctx.db.scalar(text("SELECT to_regclass('public.agent_flow') IS NOT NULL"))
    )


def summary(db, run):
    f = flow.flow(db, run.id)
    items = db.execute(
        text("""SELECT b.unit_id,b.skill,b.phase,b.quality,b.finding,
            u.state,u.ready_at,u.queued_at,u.finished_at,u.active_attempt_no,
            (SELECT min(a.started_at) FROM work_attempt a WHERE a.unit_id=u.id) AS started_at,
            (SELECT a.reason FROM work_attempt a WHERE a.unit_id=u.id ORDER BY attempt_no DESC LIMIT 1) AS reason,
            (SELECT jsonb_build_object('decision',d.decision,'reason',d.reason,'at',d.created_at)
             FROM agent_review d WHERE d.unit_id=u.id ORDER BY revision DESC LIMIT 1) AS review
            FROM agent_branch b JOIN work_unit u ON u.id=b.unit_id
            WHERE b.run_id=:r ORDER BY u.stage DESC,u.shard"""),
        {"r": run.id},
    ).mappings()
    usage = db.execute(
        text("""SELECT reserved,settled,ceiling,
             (SELECT coalesce(sum(pending),0) FROM budget_hold WHERE account_id=a.id) AS pending
             FROM budget_account a WHERE run_id=:r"""),
        {"r": run.id},
    ).one()
    return {
        "id": str(run.id),
        "revision": run.revision,
        "state": run.state,
        "reason": run.reason,
        "phase": f.phase,
        "created_at": run.created_at.isoformat(),
        "expires_at": run.expires_at.isoformat(),
        "branches": [
            {
                k: v.isoformat() if hasattr(v, "isoformat") else str(v) if k == "unit_id" else v
                for k, v in b.items()
            }
            for b in items
        ],
        "budget": {
            "held": int(usage.reserved),
            "pending": int(usage.pending),
            "used": int(usage.settled),
            "limit": int(usage.ceiling),
        },
        "targets": [{"key": key, "question": reg.QUESTIONS[key]} for key in f.targets],
        "decision": f.decision,
        "batch": str(f.batch_id) if f.batch_id else None,
        "summary": digest([f.plan, f.targets, run.revision]),
    }


def view(ctx, case_id, run_id=None):
    with ai_routes.authorized(ctx, case_id, "agent_view") as p:
        if not available(ctx):
            raise Problem(404)
        plan = flow.plan(p["cid"], p["member"])
        runs = ctx.db.execute(
            text(
                ai_routes.QUERY
                + """ AND r.sample='evidence-lab'
                         ORDER BY r.created_at DESC,r.id DESC"""
            ),
            p,
        ).all()
        item = None
        if runs or run_id:
            ident = as_id(run_id) if run_id else runs[0].id
            row = next((r for r in runs if r.id == ident), None)
            if not row:
                raise Problem(404)
            run = ctx.db.execute(
                text("SELECT * FROM ai_run WHERE id=:id FOR SHARE"), {"id": ident}
            ).one()
            if not flow.valid(ctx.db, run):
                raise Problem(404)
            item = summary(ctx.db, run)
        return {
            "plan": plan,
            "signature": digest(plan),
            "sources": reg.manifest()["sources"],
            "labels": reg.LABELS,
            "run": item,
            "history": [{"id": str(r.id), "created_at": r.created_at.isoformat()} for r in runs],
        }


def command(ctx, case_id, action, body, run_id=None):
    with ai_routes.authorized(ctx, case_id, "agent_" + action, writing=True) as p:
        if not available(ctx):
            raise Problem(404)
        key = as_id(ctx.request.headers.get("Idempotency-Key"), 400)
        with ctx.db.begin_nested():
            if action == "start":
                fields(body, ("signature",))
                res = flow.start(ctx.db, p, body["signature"], key, ctx.rid)
                ctx.success_status = 202
            else:
                ai_routes.find_run(ctx, p, run_id)
                run = ai.run_row(ctx.db, as_id(run_id))
                if run.sample != flow.SAMPLE:
                    raise Problem(404)
                version = re.fullmatch(r'"([0-9]{1,18})"', ctx.request.headers.get("If-Match", ""))
                if not version:
                    raise Problem(412)
                fields(
                    body,
                    ("choice", "summary")
                    if action == "decision"
                    else ("decision", "reason", "unit_id"),
                )
                fn = flow.decide if action == "decision" else flow.review
                res = fn(ctx.db, p, run, body, key, ctx.rid, int(version[1]))
            auth.touch(ctx)
            return res


def register(app, execute):
    if not app.state.ai_fixtures or not flow.enabled(app.state.runtime.db.url.database):
        return
    base = PREFIX + "/cases/{case_id}/agent-runs"

    @app.get(base)
    def current(request: Request, case_id: str):
        return execute(request, view, case_id)

    @app.get(base + "/{run_id}")
    def detail(request: Request, case_id: str, run_id: str):
        return execute(request, view, case_id, run_id)

    @app.post(base)
    def start(request: Request, case_id: str, body: dict):
        return execute(request, command, case_id, "start", body)

    @app.post(base + "/{run_id}/decision")
    def decision(request: Request, case_id: str, run_id: str, body: dict):
        return execute(request, command, case_id, "decision", body, run_id)

    @app.post(base + "/{run_id}/review")
    def review(request: Request, case_id: str, run_id: str, body: dict):
        return execute(request, command, case_id, "review", body, run_id)
