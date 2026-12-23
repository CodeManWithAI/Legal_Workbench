import os
import secrets
from datetime import UTC, datetime
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text

COOKIE = (
    "caseaxis_agent_sid"
    if os.getenv("CASEAXIS_AGENT_LAB") == "1"
    and os.getenv("CASEAXIS_DB", "").startswith("caseaxis_test_")
    else "caseaxis_sid"
)
PREFIX = "/api/v1"
ERRORS = {
    400: ("INVALID_INPUT", "请检查输入或重新进行查询。"),
    401: ("AUTH_REQUIRED", "请重新验证身份。"),
    403: ("FORBIDDEN", "页面验证已失效，请刷新。"),
    404: ("NOT_FOUND", "案件不存在或不可见。"),
    409: ("DEVICE_LIMIT", "已有三台设备在线，请先退出一台。"),
    412: ("STALE_REVISION", "资料已更新，请刷新并核对后再提交。"),
    422: ("INVALID_INPUT", "文件无法接收。"),
    429: ("LOGIN_LIMITED", "登录已受限，请十五分钟后再试。"),
    503: ("SERVICE_UNAVAILABLE", "服务暂不可用，请稍后重试。"),
}


BUSINESS_ERRORS = {
    "REVIEW_BLOCKED": "论证准备项尚未满足，请核对预检结果。",
    "BUDGET_BLOCKED": "本次运行未获得足够额度。",
    "BAD_REFERENCE": "请核对引用、原文位置及输入范围。",
    "UPLOAD_REVOKED": "上传授权已失效，请联系本案主办律师。",
    "PART_CONFLICT": "该分片内容与原记录不同，请回查清单。",
    "HASH_MISMATCH": "文件或分片校验失败，请重新选择原文件。",
    "QUOTA_EXCEEDED": "文件超过当前限额，请调整清单。",
    "NOT_READY": "原件尚未通过检查或已被封锁。",
    "INVALID_FIELD": "请检查必填项、人员、范围和有效期。",
    "STATE_CONFLICT": "当前状态不允许此操作，请刷新后核对。",
    "KEY_CONFLICT": "请求内容已变化，请重新确认。",
    "DENIED": "没有此操作权限或确认已失效，请重新核对。",
    "PASSWORD_INVALID": "密码不正确，请重新输入。",
    "STEP_LIMITED": "密码确认暂时受限，请十五分钟后再试。",
}


class Problem(Exception):
    def __init__(self, status, code=None):
        self.code = code
        self.status = status


def result(rid, data=None, status=200, reason=None):
    obj = {"request_id": str(rid)}
    if status in (200, 201, 202):
        obj["data"] = jsonable_encoder(data)
    else:
        code, message = ERRORS[status]
        if reason:
            code, message = ("FORBIDDEN" if reason == "DENIED" else reason), BUSINESS_ERRORS[reason]
            if status == 409 and reason == "QUOTA_EXCEEDED":
                message = "额度仍然不足，补足后再继续。"
        obj["error"] = {"code": code, "message": message, "retryable": status == 503}
    return JSONResponse(obj, status_code=status, headers={"Cache-Control": "no-store"})


def timestamp(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def token():
    return secrets.token_urlsafe(32)


def audit(db, rid, event, reason, row=None, success=False):
    db.execute(
        text("""INSERT INTO identity_audit
      (request_id, account_id, membership_id, event, result, reason)
      VALUES (:rid,:uid,:mid,:event,:result,:reason)"""),
        {
            "rid": rid,
            "uid": row.account_id if row else None,
            "mid": row.membership_id if row else None,
            "event": event,
            "result": "ok" if success else "deny",
            "reason": reason,
        },
    )


class Context:
    def __init__(self, rt, request, db, rid=None):
        self.rt, self.request, self.db = rt, request, db
        self.cache, self.prefix = rt.cache, rt.prefix
        self.rid = rid or uuid4()
        self.sid = request.cookies.get(COOKIE, "")
        self.cookie = None
        self.new_session = None
        self.success_status = 200
        self.reason = None

    def response(self, data, status):
        if isinstance(data, Response):
            data.headers["Cache-Control"] = "no-store"
            data.headers["X-Request-ID"] = str(self.rid)
            return data
        res = result(self.rid, data, status, self.reason)
        if self.cookie is not None:
            value, ttl = self.cookie
            res.set_cookie(
                COOKIE, value, path=PREFIX, max_age=ttl, secure=True, httponly=True, samesite="lax"
            )
        return res
