"""收件写入与读取共用同一鉴权边界。对象 I/O 期间释放案件锁。"""

from dataclasses import dataclass
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from sqlalchemy.exc import IntegrityError

from . import auth
from .access import actor, as_id, membership
from .operations import Operation, conflict, digest
from .protocol import Problem
from .runtime import CFG
from .team import ACTIONS, instant

MIB = 1024**2
DEFAULTS = {
    "part_size": 2 * MIB,
    "max_file": 32 * MIB,
    "max_items": 10,
    "max_batch": 96 * MIB,
    "max_case": 512 * MIB,
    "session_minutes": 15,
    "retention_hours": 24,
}
LIMITS = {k: int(CFG.get("INTAKE_" + k.upper(), v)) for k, v in DEFAULTS.items()}


def quota(ok):
    if not ok:
        raise Problem(422, "QUOTA_EXCEEDED")


def denied(upload=False):
    raise Problem(403, "UPLOAD_REVOKED" if upload else "DENIED")


@dataclass
class Transfer:
    perform: object


class Intake(Operation):
    def prepare(self):
        r = self.ctx.request
        read_post = (
            "org_conflict_status",
            "org_browse", "parse_plan", "org_check_conflicts", "org_check_case_conflicts", "org_retrieve",
            "org_review_leads", "org_evidence_graph", "org_strategy_preview",
        )
        self.writing = r.method != "GET" and self.action not in read_post
        self.scope = actor(self.ctx, writing=self.writing)
        if self.action in read_post:
            auth.csrf(self.ctx, self.ctx.record["csrf"])
        self.case = membership(self.ctx, self.scope, r.path_params["case_id"], lock=True)
        self.cid = self.case.id
        self.viewer = self.case.member_id
        self.manager = self.case.manager
        self.now = instant(self.ctx)
        self.scope.update(viewer=self.viewer, now=self.now)
        self.key = (
            uuid4()
            if not self.writing or r.method == "PUT"
            else as_id(r.headers.get("Idempotency-Key"), 400)
        )
        self.path = f"{self.cid}/{self.viewer}"
        try:
            self.hash = digest(self.body)
        except (ValueError, TypeError):
            raise Problem(400) from None
        self.grants = {
            g.action: g
            for g in self.query("""SELECT g.*,
          ARRAY(SELECT coalesce(item_id,task_id) FROM grant_object WHERE grant_id=g.id ORDER BY coalesce(item_id,task_id)) AS ids
          FROM case_grant g WHERE firm_id=:firm AND case_id=:cid AND grantee_id=:viewer
          AND state='active' AND valid_from<=:now AND valid_until>:now""")
        }
        self.actions = list(ACTIONS) if self.manager else list(self.grants)
        if self.writing and self.case.status != "办理中":
            conflict()
        self.batch = self.item = None
        for k, table, attr in [
            ("batch_id", "intake_submission", "batch"),
            ("item_id", "intake_item", "item"),
        ]:
            if k not in r.path_params:
                continue
            self.target = as_id(r.path_params[k])
            self.path += f"/{self.target}"
            self.kind = table
            obj = self.query(
                f"SELECT * FROM {table} WHERE firm_id=:firm AND case_id=:cid AND id=:target FOR UPDATE"
            ).one_or_none()
            if not obj or (attr == "item" and obj.submission_id != self.batch.id):
                raise Problem(404)
            setattr(self, attr, obj)
        if self.batch:
            self.items = self.query(
                """SELECT * FROM intake_item WHERE submission_id=:b
                ORDER BY created_at,item_key FOR UPDATE""",
                b=self.batch.id,
            ).all()

    def permits(self, action, level, task=None, item=None):
        if self.manager:
            return True
        g = self.grants.get(action)
        return bool(
            g
            and level in g.levels
            and (g.scope_kind == "case" or (task if g.scope_kind == "task" else item) in g.ids)
        )

    def execute(self, handler, authorize, io):
        self.prepare()
        if authorize:
            authorize(self)
        self.old = self.replay() if self.writing else None
        if self.old is not None and self.action == "create_batch":
            from .transfer import owner

            self.batch = self.query(
                "SELECT * FROM intake_submission WHERE id=:id AND case_id=:cid", id=self.old["id"]
            ).one()
            self.items = self.query(
                "SELECT * FROM intake_item WHERE submission_id=:b", b=self.batch.id
            ).all()
            owner(self)
        if self.old is not None and self.action != "upload_session":
            return self.old
        if isinstance(io, Problem):
            raise io
        self.io = io
        with self.db.begin_nested():
            result = handler(self)
            if isinstance(result, Transfer):
                return result
            if not isinstance(result, Response):
                result = jsonable_encoder(result)
            if self.old is None and (self.writing or isinstance(result, Response)):
                self.record(
                    {}
                    if self.action == "upload_session" or isinstance(result, Response)
                    else result
                )
            if self.writing:
                auth.touch(self.ctx)
            return result


def run(ctx, handler, body, authorize, status, io=None):
    op = Intake(ctx, handler.__name__, body)
    try:
        result = op.execute(handler, authorize, io)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        error = Problem(409, "STATE_CONFLICT")
        op.record(error=error)
        raise error from None
    except Problem as error:
        if hasattr(ctx, "identity"):
            op.record(error=error)
        raise
    ctx.success_status = status
    return result


def dispatch(execute, request, handler, body=None, authorize=None, status=200):
    args = (handler, body or {}, authorize, status)
    first = execute(request, run, *args)
    if not isinstance(first, Transfer):
        return first
    try:
        outcome = first.perform()
    except Problem as exc:
        outcome = exc
    except Exception:  # noqa: BLE001 对象存储或网络错误不能把内部地址返回浏览器
        outcome = Problem(503)
    return execute(request, run, *args, outcome)
