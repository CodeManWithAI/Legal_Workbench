"""不挂载到公开应用的本地运行接口。验证用数据库只接受固定命名空间。"""

import re
import secrets
import time
from threading import Lock
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from redis.exceptions import RedisError
from sqlalchemy import text

from . import ai
from . import ai_dispatch as queue
from .ai_billing import METRICS

ALLOWED = {
    "SERVICE": {
        "outgoing": set(),
        "confirm": {"event"},
        "delivered": {"event", "pool"},
        "claim": set(),
        "recover": set(),
        "ping": set(),
    },
    "GATEWAY": {
        "ready": {"lease"},
        "begin": {"lease"},
        "local": {"lease", "version"},
        "heartbeat": {"lease"},
        "finish": {"lease", "report"},
        "ping": set(),
    },
}


def validate(role, action, body):
    if action not in ALLOWED.get(role, {}) or set(body) != ALLOWED[role][action]:
        raise ValueError()
    for k in ("event", "lease"):
        if k in body and str(UUID(body[k])) != body[k]:
            raise ValueError()
    if "pool" in body and body["pool"] not in ai.POOLS:
        raise ValueError()
    if (
        action == "local"
        and body["version"] != "missing"
        and not re.fullmatch(
            r"bge-m3/[0-9a-f]{64}/flag-[0-9.]{1,20}/tokenizers-[0-9.]{1,20}/cls/l2/1024/fp(16|32)",
            body["version"],
        )
    ):
        raise ValueError()
    if action == "finish":
        r = body["report"]
        if type(r) != dict or set(r) != {"call", "reason", "usage", "model", "elapsed_ms"}:
            raise ValueError()
        if str(UUID(r["call"])) != r["call"] or r["model"] not in queue.MODEL.values():
            raise ValueError()
        if r["reason"] not in (None, "QUALITY", "UNAVAILABLE", "TIMEOUT", "CONFIG"):
            raise ValueError()
        if type(r["elapsed_ms"]) != int or not 0 <= r["elapsed_ms"] <= 10**8:
            raise ValueError()
        if (
            type(r["usage"]) != dict
            or set(r["usage"]) - METRICS
            or any(type(v) not in (int, float) or not 0 <= v < 10**15 for v in r["usage"].values())
        ):
            raise ValueError()
        if not r["reason"] and not r["usage"]:
            raise ValueError()


def capacity(rt, slots, active):
    """短期限流只可降低容量。Redis 恢复时先从库内实际租约重建占用。"""
    key = rt.prefix + "ai:"
    try:
        with rt.cache.pipeline(transaction=False) as pipe:
            _, ceiling = pipe.set(key + "active", active, ex=10).get(key + "ceiling").execute()
        return slots if ceiling is None else max(0, min(slots, int(ceiling)))
    except (RedisError, ValueError):
        # 在数据库锁内继续核对占用，缓存失效期间只准单路执行。
        return min(1, slots)


def application(rt, cfg, slots):
    if not rt.db.url.database.startswith("caseaxis_test_"):
        raise ValueError("仅限隔离库")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    lock = Lock()
    requests = {}
    health = {}

    @app.post("/control/{action}")
    def control(action: str, request: Request, body: dict):
        role = request.headers.get("x-service", "")
        if role not in ALLOWED or not secrets.compare_digest(
            request.headers.get("authorization", "").encode(),
            b"Bearer " + cfg["AI_" + role + "_KEY"].encode(),
        ):
            raise HTTPException(403)
        try:
            if (
                request.headers["x-version"] != "1"
                or abs(time.time() - int(request.headers["x-time"])) > 30
            ):
                raise ValueError()
            nonce = UUID(request.headers["x-request"])
            validate(role, action, body)
            with lock:
                now = time.monotonic()
                if nonce in requests:
                    raise ValueError()
                requests[nonce] = now
                while requests and next(iter(requests.values())) < now - 65:
                    requests.pop(next(iter(requests)))
                health[role] = now
                alive = [key for key, seen in health.items() if now - seen < 12]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HTTPException(400) from None
        if action == "ping":
            return {"active": alive}
        with rt.db.begin() as db:
            if action == "outgoing":
                return queue.outgoing(db)
            if action == "confirm":
                return queue.confirmed(db, **body)
            if action == "delivered":
                return queue.delivered(db, **body)
            if action == "claim":
                return queue.claim(db, slots, coordinator=lambda n, a: capacity(rt, n, a))
            if action == "recover":
                from .agent_flow import recover

                recover(db)
                return queue.recover(db)
            if action == "ready":
                return queue.ready(db, **body)
            if action in ("begin", "local"):
                if action == "begin" and queue.ready(db, **body) != "simulation":
                    return None
                permit = queue.begin(db, **body)
                if permit and rt.db.url.database in (
                    "caseaxis_test_ai_lab",
                    "caseaxis_test_agent_lab",
                ):
                    # 固定合成延时只用于观察槽位及长语音排队，禁止消息指定等待值。
                    permit["delay_ms"] = {"asr": 3500, "L2": 1200}.get(permit["capability"], 0)
                return permit
            if action == "heartbeat":
                return queue.heartbeat(db, **body)
            if action == "finish":
                return queue.finish(db, **body)

    return app


def synthetic(rt, sample):
    if rt.db.url.database not in ("caseaxis_test_ai_lab", "caseaxis_test_ai_check"):
        raise ValueError("非法测试域")
    with rt.db.begin() as db:
        row = (
            db.execute(
                text("""SELECT c.id AS cid,f.firm_id AS firm,f.id AS mid,f.account_id AS uid
             FROM case_file c JOIN firm_member f ON c.lead_id=f.id
             WHERE c.case_no='YH-2026-001'""")
            )
            .mappings()
            .one()
        )
        return ai.submit(db, dict(row), row["cid"], sample, 1, uuid4(), uuid4())
