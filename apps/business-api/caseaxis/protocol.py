import secrets
from datetime import datetime, timezone
from uuid import uuid4

from fastapi.responses import JSONResponse
from sqlalchemy import text

COOKIE = "caseaxis_sid"
PREFIX = "/api/v1"
ERRORS = {
    400: ("INVALID_INPUT", "请检查输入或重新进行查询。"),
    401: ("AUTH_REQUIRED", "请重新验证身份。"),
    403: ("FORBIDDEN", "页面验证已失效，请刷新。"),
    404: ("NOT_FOUND", "案件不存在或不可见。"),
    409: ("DEVICE_LIMIT", "已有三台设备在线，请先退出一台。"),
    429: ("LOGIN_LIMITED", "登录已受限，请十五分钟后再试。"),
    503: ("SERVICE_UNAVAILABLE", "服务暂不可用，请稍后重试。"),
}


class Problem(Exception):
    def __init__(self, status):
        self.status = status


def result(rid, data=None, status=200):
    obj = {"request_id": str(rid)}
    if status == 200:
        obj["data"] = data
    else:
        code, message = ERRORS[status]
        obj["error"] = dict(code=code, message=message, retryable=status == 503)
    return JSONResponse(obj, status_code=status, headers={"Cache-Control": "no-store"})


def timestamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def token():
    return secrets.token_urlsafe(32)


def audit(db, rid, event, reason, row=None, success=False):
    db.execute(
        text("""INSERT INTO identity_audit
      (request_id, account_id, membership_id, event, result, reason)
      VALUES (:rid,:uid,:mid,:event,:result,:reason)"""),
        dict(
            rid=rid,
            uid=row.account_id if row else None,
            mid=row.membership_id if row else None,
            event=event,
            result="ok" if success else "deny",
            reason=reason,
        ),
    )


class Context:
    def __init__(self, rt, request, db, rid=None):
        self.rt, self.request, self.db = rt, request, db
        self.cache, self.prefix = rt.cache, rt.prefix
        self.rid = rid or uuid4()
        self.sid = request.cookies.get(COOKIE, "")
        self.cookie = None
        self.new_session = None

    def response(self, data, status):
        res = result(self.rid, data, status)
        if self.cookie is not None:
            value, ttl = self.cookie
            res.set_cookie(
                COOKIE, value, path=PREFIX, max_age=ttl, secure=True, httponly=True, samesite="lax"
            )
        return res
