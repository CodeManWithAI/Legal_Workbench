import logging
import os
from uuid import uuid4

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from caseaxis import auth, cases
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
                status = 200
            except Problem as error:
                # 业务拒绝仍提交失败计数及审计。
                data, status = None, error.status
        return ctx.response(data, status)
    except Exception as error:
        if ctx and ctx.new_session:
            try:
                auth.remove(ctx, *ctx.new_session)
            except Exception as cleanup:
                logging.getLogger("caseaxis").error(
                    "会话清理失败 %s %s", rid, type(cleanup).__name__
                )
        logging.getLogger("caseaxis").error("请求失败 %s %s", rid, type(error).__name__)
        return result(rid, status=503)


def create_app(rt):
    app = FastAPI(title="案轴", docs_url=None, redoc_url=None, openapi_url=None)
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
    ):
        return execute(request, cases.listing, status, case_type, q.strip(), cursor, limit)

    @app.get(PREFIX + "/cases/{case_id}")
    def detail(request: Request, case_id: str):
        return execute(request, cases.detail, case_id)

    return app


app = create_app(Runtime(os.environ.get("CASEAXIS_DB", "caseaxis")))
