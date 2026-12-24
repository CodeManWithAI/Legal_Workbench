import logging
import os
from uuid import uuid4

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from caseaxis import auth, cases, records, review, team
from caseaxis.operations import write
from caseaxis.protocol import PREFIX, Context, Problem, result
from caseaxis.runtime import Runtime


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login_key: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)


def execute(request, callback, *args, **kwargs):
    rid = uuid4()
    rt = request.app.state.runtime
    ctx = None
    try:
        with rt.db.begin() as db:
            ctx = Context(rt, request, db, rid)
            try:
                data = callback(ctx, *args, **kwargs)
                status = ctx.success_status
            except Problem as error:
                # 业务拒绝仍提交失败计数及审计。
                data, status = None, error.status
                ctx.reason = error.code
        from .intake_access import Transfer

        if isinstance(data, Transfer):
            return data
        return ctx.response(data, status)
    except Exception as error:  # noqa: BLE001 统一隔离服务异常，响应中不泄露请求内容
        if ctx and ctx.new_session:
            try:
                auth.remove(ctx, *ctx.new_session)
            except Exception as cleanup:  # noqa: BLE001 清理失败时仍须返回原请求的故障响应
                logging.getLogger("caseaxis").error(
                    "会话清理失败 %s %s", rid, type(cleanup).__name__
                )
        logging.getLogger("caseaxis").error("请求失败 %s %s", rid, type(error).__name__)
        return result(rid, status=503)


def create_app(rt):
    from .worker import lifespan

    app = FastAPI(lifespan=lifespan, title="案轴", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.runtime = rt

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return result(uuid4(), status=400)

    @app.exception_handler(HTTPException)
    async def missing(request, exc):
        return result(uuid4(), status=404)

    @app.get(PREFIX + "/auth/bootstrap")
    def bootstrap(request: Request):
        return execute(request, auth.bootstrap)

    @app.post(PREFIX + "/auth/login")
    def login(request: Request, body: Login):
        return execute(request, auth.login, body)

    @app.get(PREFIX + "/auth/session")
    def session(request: Request):
        return execute(request, auth.session)

    @app.post(PREFIX + "/auth/logout")
    def logout(request: Request):
        return execute(request, auth.session, logout=True)

    @app.get(PREFIX + "/cases")
    def listing(
        request: Request,
        status: str = Query("", max_length=60),
        case_type: str = Query("", max_length=60),
        q: str = Query("", max_length=120),
        cursor: str = Query("", max_length=4096),
        limit: int = Query(20, ge=1, le=100),
        trash: bool = False,
    ):
        return execute(request, cases.listing, status, case_type, q.strip(), cursor, limit, trash)

    @app.get(PREFIX + "/cases/{case_id}")
    def detail(request: Request, case_id: str):
        return execute(request, cases.detail, case_id)

    from . import rule_packs

    @app.get(PREFIX + "/rule-packs")
    def pack_index(request: Request):
        return execute(request, rule_packs.index)

    @app.post(PREFIX + "/rule-packs")
    def change_pack(request: Request, body: dict):
        return execute(request, rule_packs.change, body)

    @app.get(PREFIX + "/case-options")
    def options(request: Request):
        return execute(request, records.options)

    @app.post(PREFIX + "/cases")
    def create(request: Request, body: dict):
        return execute(request, write, "create", body, records.create)

    @app.patch(PREFIX + "/cases/{case_id}")
    def edit(request: Request, case_id: str, body: dict):
        return execute(request, write, "edit", body, records.edit, case_id)

    @app.post(PREFIX + "/cases/{case_id}/trash")
    def trash_case(request: Request, case_id: str, body: dict):
        return execute(request, write, "case_trash", body, records.recycle, case_id)

    @app.post(PREFIX + "/cases/{case_id}/restore")
    def restore_case(request: Request, case_id: str, body: dict):
        return execute(request, write, "case_restore", body, records.recycle, case_id)

    @app.post(PREFIX + "/auth/step-up")
    def step_up(request: Request, body: dict):
        return execute(request, review.verify, body)

    @app.get(PREFIX + "/cases/{case_id}/candidates")
    def candidates(request: Request, case_id: str, purpose: str = "member"):
        return execute(request, team.choices, case_id, purpose)

    @app.post(PREFIX + "/cases/{case_id}/members")
    def add(request: Request, case_id: str, body: dict):
        return execute(request, write, "add", body, team.add, case_id)

    @app.get(PREFIX + "/cases/{case_id}/members")
    def members(
        request: Request,
        case_id: str,
        limit: int = Query(20, ge=1, le=100),
        cursor: str = Query("", max_length=4096),
    ):
        return execute(request, team.browse, case_id, "members", limit, cursor)

    @app.post(PREFIX + "/cases/{case_id}/grants")
    def grant(request: Request, case_id: str, body: dict):
        return execute(request, write, "grant", body, team.grant, case_id)

    @app.post(PREFIX + "/cases/{case_id}/grants/{object_id}/revoke")
    def revoke(request: Request, case_id: str, body: dict, object_id: str):
        return execute(request, write, "revoke", body, team.revoke, case_id, object_id)

    @app.post(PREFIX + "/cases/{case_id}/members/{object_id}/remove")
    def remove(request: Request, case_id: str, body: dict, object_id: str):
        return execute(request, write, "remove", body, team.remove, case_id, object_id)

    @app.get(PREFIX + "/cases/{case_id}/grants")
    def grants(
        request: Request,
        case_id: str,
        limit: int = Query(20, ge=1, le=100),
        cursor: str = Query("", max_length=4096),
        grantee_id: str | None = None,
        action: str | None = None,
    ):
        return execute(request, team.browse, case_id, "grants", limit, cursor, grantee_id, action)

    @app.post(PREFIX + "/cases/{case_id}/handover")
    def handover(request: Request, case_id: str, body: dict):
        return execute(request, write, "handover", body, team.handover, case_id)

    @app.post(PREFIX + "/cases/{case_id}/grants/{object_id}/confirm")
    def confirm(request: Request, case_id: str, body: dict, object_id: str):
        return execute(request, write, "confirm", body, team.confirm, case_id, object_id)

    @app.get(PREFIX + "/cases/{case_id}/audit")
    def audit(
        request: Request,
        case_id: str,
        limit: int = Query(20, ge=1, le=100),
        cursor: str = Query("", max_length=4096),
    ):
        return execute(request, team.browse, case_id, "audit", limit, cursor)

    from .intake_routes import register

    register(app, execute)
    from . import ai_routes, legal, organization_routes, parse_routes, semantic_budget

    parse_routes.register(app, execute)

    organization_routes.register(app, execute)
    ai_routes.register(app, execute)
    from . import agent_routes

    agent_routes.register(app, execute)
    semantic_budget.register(app, execute)
    legal.register(app, execute)
    return app


app = create_app(Runtime(os.environ.get("CASEAXIS_DB", "caseaxis")))
