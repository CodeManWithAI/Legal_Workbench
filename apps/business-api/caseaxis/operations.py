"""案件的写入边界。成功事件和业务结果一起提交，拒绝事件在保存点外记录。"""

import hashlib
import json
from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .access import actor, as_id, manage, membership
from .protocol import Problem


def digest(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def invalid():
    raise Problem(400, "INVALID_FIELD")


def conflict():
    raise Problem(409, "STATE_CONFLICT")


def fields(body, required, allowed=()):
    if not set(required) <= body.keys() or body.keys() - set(required) - set(allowed):
        invalid()


def string(value, maximum=160):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.strip()) > maximum
        or "\x00" in value
    ):
        invalid()
    return value.strip()


class Operation:
    def __init__(self, ctx, action, body):
        self.ctx = ctx
        self.db = ctx.db
        self.action = action
        self.body = body
        self.event = uuid4()
        self.meta = {}
        self.case = None
        self.cid = None
        self.target = None
        self.kind = "case"

    def bind(self, case_id, object_id=None):
        self.scope = actor(self.ctx, writing=True)
        self.key = as_id(self.ctx.request.headers.get("Idempotency-Key"), 400)
        self.hash = digest(self.body)
        if case_id is None:
            if not self.ctx.identity.can_lead:
                raise Problem(403, "DENIED")
            self.path = "cases"
            return
        self.case = membership(
            self.ctx, self.scope, case_id, lock=True,
            allow_trash=self.action in ("case_trash", "case_restore"),
        )
        self.cid = self.case.id
        manage(self.case)
        self.target = as_id(object_id) if object_id else self.cid
        self.path = f"{self.cid}/{self.target}"

    def match(self, revision):
        if self.ctx.request.headers.get("If-Match") != f'"{revision}"':
            raise Problem(412)

    def query(self, sql, **values):
        return self.db.execute(
            text(sql), {**self.scope, "cid": self.cid, "target": self.target, **values}
        )

    def replay(self):
        row = self.query(
            """SELECT case_id,body_digest,result_ref FROM case_audit
            WHERE firm_id=:firm AND actor_account_id=:uid AND outcome='ok'
              AND target_key=:path AND action=:act AND write_key=:key""",
            act=self.action,
            path=self.path,
            key=self.key,
        ).one_or_none()
        if not row:
            return None
        if self.action == "create":
            manage(membership(self.ctx, self.scope, row.case_id))
        if row.body_digest != self.hash:
            raise Problem(409, "KEY_CONFLICT")
        return row.result_ref

    def record(self, result=None, error=None):
        who = self.ctx.identity
        ok = error is None
        self.db.execute(
            text("""INSERT INTO case_audit
          (id, firm_id,case_id, actor_account_id,actor_member_id,actor_role,action,object_kind,object_id,
           request_id,outcome,reason_code,details,write_key,target_key,body_digest,result_ref)
          VALUES (:id,:f,:c,:uid,:mid,:role,:act,:kind,:obj,:rid,:outcome,:reason,:details,:key,:path,:digest,:result)"""),
            {
                "id": self.event,
                "f": who.firm_id,
                "c": self.cid if self.case or ok else None,
                "uid": who.account_id,
                "mid": who.membership_id,
                "role": self.case.case_role if self.case else who.role,
                "act": self.action,
                "kind": self.kind,
                "obj": self.target if ok else None,
                "rid": self.ctx.rid,
                "outcome": "ok" if ok else "deny",
                "reason": None if ok else error.code or str(error.status),
                "details": Jsonb(self.meta if ok else {}),
                "key": self.key if ok else None,
                "path": self.path if ok else None,
                "digest": self.hash if ok else None,
                "result": Jsonb(result) if ok else None,
            },
        )

    def perform(self, handler, case_id, object_id):
        self.bind(case_id, object_id)
        old = self.replay()
        if old is not None:
            return old
        if self.case and self.action not in ("confirm", "revoke"):
            self.match(self.case.revision)
        with self.db.begin_nested():
            result = handler(self)
            if self.case:
                version = self.query("""UPDATE case_file SET revision=revision+1,
                    updated_at=clock_timestamp() WHERE id=:cid AND firm_id=:firm RETURNING revision""").scalar_one()
                self.meta.update(before=self.case.revision, after=version)
                result["case_revision"] = version
                if self.kind != "grant":
                    result["revision"] = version
            leads = self.query("""SELECT count(*) FROM case_member m JOIN case_file c ON c.id=m.case_id
              JOIN firm_member f ON m.membership_id=f.id
              WHERE c.firm_id=:firm AND c.id=:cid AND m.active AND m.is_lead
                AND c.lead_id=f.id AND f.active AND f.can_lead""").scalar_one()
            if leads != 1:
                conflict()
            self.record(result)
            self.db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            return result


def write(ctx, action, body, handler, case_id=None, object_id=None):
    op = Operation(ctx, action, body)
    try:
        answer = op.perform(handler, case_id, object_id)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        denied = Problem(409, "STATE_CONFLICT")
        op.record(error=denied)
        raise denied from None
    except Problem as error:
        if hasattr(ctx, "identity"):
            op.record(error=error)
        raise
    if action in ("create", "add", "grant", "confirm"):
        ctx.success_status = 201
    return answer
