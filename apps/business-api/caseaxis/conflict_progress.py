"""临时保存全案核查进度和版本引用。工作区在每次读取、开始和结束时重新核权。"""

import json
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

from starlette.background import BackgroundTask

from .intake_access import Transfer
from .operations import digest
from .protocol import result

RUN_TTL = 300
RESULT_TTL = 6 * 3600


def scope_key(op, facts):
    docs = sorted({i for row in facts.values() for i in row["items"]})
    scope = digest([
        str(op.scope["firm"]), str(op.cid), str(op.viewer), str(op.scope["uid"]),
        sorted(facts), [(i, op.docs[i]["revision"], sorted(op.rights[i])) for i in docs],
    ])
    return op.ctx.prefix + "conflict:v1:" + scope


def legacy(op, version):
    # 仅补算本人在完全相同工作区主动执行过、旧版未缓存明细的最近一次核查。
    row = op.query(
        """SELECT body_digest,details FROM case_audit
           WHERE firm_id=:firm AND case_id=:cid AND actor_account_id=:uid AND actor_member_id=:mid
           AND action='org_check_case_conflicts' AND outcome='ok'
           AND occurred_at > now() - interval '24 hours'
           ORDER BY occurred_at DESC,id DESC LIMIT 1"""
    ).first()
    return bool(row and row.body_digest == digest({"version": version})
                and row.details.get("inputs") and not row.details.get("background"))


def read(rt, key):
    raw = rt.cache.get(key)
    if not raw:
        return None
    state = json.loads(rt.cipher.decrypt(raw.encode()))
    if state.pop("scope") != key:
        return None
    return state


@dataclass
class Scan(Transfer):
    rt: object
    key: str
    state: dict
    previous: str | None
    last: float = 0

    def publish(self, ttl=RUN_TTL):
        value = self.rt.cipher.encrypt(json.dumps({**self.state, "scope": self.key}).encode()).decode()
        # 旧任务过期或被替换后，其迟到的回包不能覆盖新任务。
        ok = self.rt.cache.eval(
            """if (redis.call('get',KEYS[1]) or '') ~= ARGV[1] then return 0 end
               redis.call('set',KEYS[1],ARGV[2],'EX',ARGV[3]); return 1""",
            1, self.key, self.previous or "", value, ttl,
        )
        if ok:
            self.previous = value
        return bool(ok)

    def progress(self, stage, done, total):
        now = monotonic()
        if stage == self.state["stage"] and done < total and now - self.last < 0.4:
            return
        self.last = now
        self.state.update(stage=stage, done=done, total=total)
        self.publish()

    def response(self, complete):
        response = result(uuid4(), self.state)
        response.background = BackgroundTask(self.finish, complete)
        return response

    def finish(self, complete):
        try:
            response = complete()
            if response.status_code == 200:
                self.state.update(state="done", report=json.loads(response.body)["data"])
            else:
                self.state.update(state="stale" if response.status_code in (401, 403, 404, 412) else "failed")
        except Exception:  # noqa: BLE001 不保留原文和模型异常
            self.state.update(state="failed")
        self.state["finished"] = self.rt.now()
        self.publish(RESULT_TTL)


def status(op, facts, version):
    cached = read(op.ctx.rt, scope_key(op, facts))
    if cached:
        return cached
    return {"state": "recoverable" if legacy(op, version) else "idle"}


def begin(op, facts, version, recover, work):
    rt = op.ctx.rt
    key = scope_key(op, facts)
    previous = rt.cache.get(key)
    if previous:
        current = read(rt, key)
        if current and (current["state"] == "running" or recover):
            return current
    if recover and not legacy(op, version):
        return {"state": "idle"}
    state = {
        "state": "running", "id": str(uuid4()), "started": rt.now(), "restoring": recover,
        "stage": "prepare", "done": 0, "total": len(facts),
    }
    task = Scan(lambda: work(task.progress), rt, key, state, previous)
    if task.publish():
        return task
    return read(rt, key) or {"state": "failed"}
