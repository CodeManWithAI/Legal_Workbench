"""日常论证的专用本机派发器。出站前后各核验一次，事务外执行生成。"""

import asyncio
import logging
import os
from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import (
    ai,
    ai_billing,
)
from . import argument_pipeline as pipeline
from . import argument_protocol as protocol
from . import argument_roles as roles
from . import argument_scope as scope
from .mining_worker import owner_workspace
from .operations import digest
from .protocol import Problem

LOG = logging.getLogger("caseaxis")


def transition(db, row, state, reason=None, uncovered=None, fixes=()):
    payload = dict(row.coverage)
    if fixes:
        payload.setdefault("format_fixes", {})[row.phase] = [
            k for k in protocol.FIXES if k in fixes
        ]
    if uncovered:
        payload["uncovered"] = payload.get("uncovered", []) + uncovered
    result = db.execute(
        text("""UPDATE argument_run SET state=:state,stop_reason=:reason,
        coverage=:coverage,revision=revision+1 WHERE id=:id RETURNING *"""),
        {"state": state, "reason": reason, "coverage": Jsonb(payload), "id": row.id},
    ).one()
    rid = uuid4()
    db.execute(
        text("""INSERT INTO argument_event(firm_id,case_id,run_id,seq,action,state,reason,request_id)
        VALUES(:firm_id,:case_id,:id,:revision,'worker',:state,:stop_reason,:request)"""),
        dict(result._mapping, request=rid),
    )
    task = ai.change(db, row.ai_run_id, state, reason)
    ai.audit(db, task, "argument_worker", rid)


def locked(db, ident, *, lease=None, unit=None):
    # 与浏览器相同的加锁顺序。不能依赖领取时的案件身份。
    db.execute(
        text("""SELECT c.id FROM case_file c JOIN argument_run r
        ON c.id=r.case_id AND c.firm_id=r.firm_id WHERE r.id=:id FOR NO KEY UPDATE OF c"""),
        {"id": ident},
    )
    return db.execute(
        text("""SELECT r.*,s.id AS step,s.work_unit_id AS unit,s.prompt_version,
         s.context_digest,s.phase,u.active_attempt_no AS generation,u.state AS unit_state,
         extract(epoch FROM r.deadline-clock_timestamp())::int AS remaining
         FROM argument_run r JOIN ai_run a ON a.id=r.ai_run_id AND a.purpose=r.purpose
         JOIN argument_step s ON s.run_id=r.id
         JOIN work_unit u ON u.id=s.work_unit_id AND u.pool='argument:local'
         WHERE r.id=:id AND r.purpose IN ('ARGUMENT','PRACTICE') AND (u.id=CAST(:unit AS uuid) OR EXISTS (
             SELECT 1 FROM work_attempt w WHERE w.unit_id=u.id AND w.lease_id=CAST(:lease AS uuid)))
         FOR UPDATE OF r,u"""),
        {"id": ident, "unit": unit, "lease": lease},
    ).one()


def verify(db, row):
    if row.remaining <= {"followup": 240, "rebuttal": 120}.get(row.phase, 0) or not scope.enabled(
        db
    ):
        raise Problem(409)
    op = owner_workspace(db, row)
    plan = scope.load_plan(op, row.plan_id)
    route = plan.payload["route"]
    if not scope.valid(op, plan):
        raise Problem(412)
    ctx = scope.context(plan.scope)
    if (
        not route
        or route != (roles.practice_route() if row.purpose == "PRACTICE" else scope.local_route())
        or row.context_digest != digest(ctx)
        or row.prompt_version != roles.version(row.phase, row.mode)
    ):
        raise Problem(409)
    if len(plan.payload["phases"]) > 1 and not scope.standard():
        raise Problem(409)
    if row.purpose == "PRACTICE":
        from . import argument_practice

        packet = argument_practice.packet(op, row, plan)
    else:
        packet = pipeline.packet(op, row, plan)
    if not roles.fits(packet, route):
        raise Problem(409)
    return op, packet, route


def claim(db):
    if not scope.enabled(db):
        return
    candidate = db.execute(
        text("""SELECT r.id,u.id AS unit FROM argument_run r JOIN argument_step s ON s.run_id=r.id
        JOIN work_unit u ON u.id=s.work_unit_id JOIN ai_outbox o ON o.unit_id=u.id
        LEFT JOIN work_attempt a ON a.unit_id=u.id AND a.ended_at IS NULL
        WHERE (r.purpose='ARGUMENT' OR (r.purpose='PRACTICE' AND :practice)) AND
        ((r.state='QUEUED' AND u.state='QUEUED' AND o.state='ready'
          AND o.generation=u.active_attempt_no+1 AND o.due_at<=clock_timestamp())
        OR (a.lease_until<=clock_timestamp() AND o.generation=a.attempt_no)
        OR (r.state='PAUSED' AND r.deadline<=clock_timestamp() AND a.id IS NULL))
        ORDER BY r.created_at,u.shard LIMIT 1"""),
        {"practice": os.getenv("CASEAXIS_HEARING") == "1"},
    ).first()
    if not candidate:
        return
    ident = candidate.id
    row = locked(db, ident, unit=candidate.unit)
    old = db.execute(
        text("""SELECT a.*,a.lease_until<=clock_timestamp() AS expired,
         i.call_key FROM work_attempt a LEFT JOIN invocation_log i ON i.attempt_id=a.id
         WHERE a.unit_id=:u AND a.ended_at IS NULL FOR UPDATE OF a"""),
        {"u": row.unit},
    ).first()
    if old:
        if not old.expired:
            return
        end_attempt(db, old.id, "EXPIRED")
        if old.call_key:
            # 受理不明，保留原调用号。恢复后也不能按新号再次生成。
            pending(db, row, old.call_key)
            return
        db.execute(
            text("UPDATE work_unit SET state='QUEUED' WHERE id=:u AND state='RUNNING'"),
            {"u": row.unit},
        )
        if row.state not in ("RUNNING", "PAUSED"):
            return
        ai.enqueue(db, row.ai_run_id)
        if row.state == "RUNNING":
            transition(db, row, "QUEUED")
        return
    if row.state == "PAUSED" and row.remaining <= 0:
        transition(db, row, "FAILED", "暂停期间已超过时限")
        return
    if row.state != "QUEUED" or row.unit_state != "QUEUED":
        return
    if row.remaining <= 0 or row.generation >= 3:
        transition(db, row, "FAILED", "已达到时限或未发送恢复次数上限")
        return
    generation = row.generation + 1
    params = {"u": row.unit, "g": generation}
    if not db.execute(
        text("""UPDATE ai_outbox SET state='claimed'
         WHERE unit_id=:u AND generation=:g AND state='ready'"""),
        params,
    ).rowcount:
        return
    db.execute(
        text("UPDATE work_unit SET state='RUNNING',active_attempt_no=:g WHERE id=:u"), params
    )
    lease = db.scalar(
        text("""INSERT INTO work_attempt(unit_id,attempt_no,lease_until,state)
         VALUES(:u,:g,clock_timestamp()+interval '150 seconds','CLAIMED') RETURNING lease_id"""),
        params,
    )
    transition(db, row, "RUNNING")
    return ident, lease


def attempt_for(db, row, lease):
    return db.execute(
        text("""SELECT *,lease_until<=clock_timestamp() AS expired
        FROM work_attempt WHERE unit_id=:u AND attempt_no=:n AND lease_id=:l AND ended_at IS NULL
        FOR UPDATE"""),
        {"u": row.unit, "n": row.generation, "l": lease},
    ).first()


def end_attempt(db, attempt, state):
    db.execute(
        text("UPDATE work_attempt SET ended_at=clock_timestamp(),state=:s WHERE id=:id"),
        {"id": attempt, "s": state},
    )


def dispatch(db, ident, lease):
    row = locked(db, ident, lease=lease)
    attempt = attempt_for(db, row, lease)
    if not attempt or attempt.expired or attempt.state != "CLAIMED":
        return
    if row.state != "RUNNING":
        end_attempt(db, attempt.id, "STOPPED")
        if row.state == "PAUSED":
            db.execute(text("UPDATE work_unit SET state='QUEUED' WHERE id=:u"), {"u": row.unit})
            ai.enqueue(db, row.ai_run_id)
        return
    try:
        _, packet, route = verify(db, row)
    except (Problem, ValueError):
        end_attempt(db, attempt.id, "STOPPED")
        db.execute(text("UPDATE work_unit SET state='FAILED' WHERE id=:u"), {"u": row.unit})
        transition(db, row, "STALE", "权限、依据、时限或生成配置已变化")
        return
    call = db.execute(
        text("""INSERT INTO invocation_log(run_id,unit_id,attempt_id,component_id,
        model,mode,capability,outcome,sent_at) SELECT :ai,:u,:a,b.component_id,c.model,'local',
        :cap,'SENT',clock_timestamp() FROM execution_binding b
        JOIN component_version c ON c.id=b.component_id WHERE b.unit_id=:u AND b.policy='argument-local'
        AND b.limits=:limits RETURNING call_key"""),
        {
            "ai": row.ai_run_id,
            "u": row.unit,
            "a": attempt.id,
            "limits": Jsonb(route),
            "cap": row.purpose.lower() + "." + row.phase,
        },
    ).scalar_one()
    db.execute(text("UPDATE work_attempt SET state='SENT' WHERE id=:a"), {"a": attempt.id})
    reserve = {"followup": 240, "rebuttal": 120}.get(row.phase, 0)
    return call, packet, route, min(row.remaining - reserve, route["timeout"])


def pending(db, row, call):
    db.execute(text("UPDATE invocation_log SET outcome='PENDING' WHERE call_key=:k"), {"k": call})
    ai_billing.adjust(
        db,
        ai.run_row(db, row.ai_run_id),
        "pending:" + str(call),
        "pending",
        0,
        call,
        reservation=row.step,
    )
    db.execute(
        text("UPDATE work_unit SET state='BLOCKED' WHERE id=:u AND state='RUNNING'"),
        {"u": row.unit},
    )
    if row.state in ("PAUSED", "RUNNING"):
        transition(db, row, "PENDING_COST", "未收到可核回执，已停止派发，禁止自动重试")


def store_output(op, row, attempt, out, fixes=()):
    result = op.query(
        """INSERT INTO work_result(unit_id,attempt_id,digest,execution_status,
        quality_status,uncovered) VALUES(:u,:a,:d,'SUCCEEDED','VALIDATED',:missing) RETURNING id""",
        u=row.unit,
        a=attempt.id,
        d=digest(out),
        missing=Jsonb(out["uncovered"]),
    ).scalar_one()
    if row.purpose == "ARGUMENT":
        pipeline.persist(op, row, out)
    if out.get("directions"):
        row.coverage["directions"] = out["directions"]
    op.query("UPDATE argument_step SET accepted_result_id=:r WHERE id=:s", r=result, s=row.step)
    op.query(
        """UPDATE work_unit SET accepted_result_id=:r,state='SUCCEEDED',
             finished_at=clock_timestamp() WHERE id=:u""",
        u=row.unit,
        r=result,
    )
    end_attempt(op.db, attempt.id, "SUCCEEDED")
    if row.purpose == "PRACTICE":
        from . import argument_practice

        state = argument_practice.store(op, row, out)
        transition(op.db, row, state, uncovered=out["uncovered"], fixes=fixes)
        return
    skip = []
    if row.phase == "challenge":
        op.query("UPDATE argument_run SET round=1 WHERE id=:run", run=row.id)
        if not out["records"]:
            skip = ["response", "followup", "rebuttal"]
    if row.mode == "limited" and row.phase == "response":
        entries, _ = pipeline._parts(op, row, pipeline.READS["followup"])
        if not pipeline.candidates([p.payload for p in entries]) or row.remaining < 3 * 120:
            skip = ["followup", "rebuttal"]
            if row.remaining < 3 * 120:
                out = out | {"uncovered": [*out["uncovered"], "追问时间不足，预留独审时间"]}
    if row.phase == "followup":
        if out["records"]:
            op.query("UPDATE argument_run SET round=2 WHERE id=:run", run=row.id)
        else:
            skip = ["rebuttal"]
    if skip:
        op.query(
            """UPDATE work_unit SET state='SKIPPED',finished_at=clock_timestamp()
          WHERE run_id=:ai AND stage=ANY(:skip) AND state='WAITING'""",
            ai=row.ai_run_id,
            skip=skip,
        )
    # 预读与起稿没有相互依赖，单机顺序领取时也不共享上下文。
    op.query(
        """UPDATE work_unit u SET state='QUEUED'
        WHERE u.run_id=:ai AND u.state='WAITING' AND NOT EXISTS (
          SELECT 1 FROM work_input i JOIN work_unit upstream ON upstream.id=i.upstream_id
          WHERE i.unit_id=u.id AND upstream.state NOT IN ('SUCCEEDED','SKIPPED'))""",
        ai=row.ai_run_id,
    )
    if op.query(
        "SELECT 1 FROM work_unit WHERE run_id=:ai AND state='QUEUED'", ai=row.ai_run_id
    ).first():
        ai.enqueue(op.db, row.ai_run_id)
        transition(op.db, row, "QUEUED", uncovered=out["uncovered"], fixes=fixes)
    else:
        reason = (
            "七项审查已返回，待主办复核"
            if row.phase == "review"
            else "我方稿待核对，尚未进行独立审查"
        )
        transition(op.db, row, "AWAITING_REVIEW", reason, out["uncovered"], fixes)


def finish(db, ident, lease, call, reply):
    row = locked(db, ident, lease=lease)
    attempt = attempt_for(db, row, lease)
    invocation = db.execute(
        text("""SELECT i.*,b.limits FROM invocation_log i JOIN execution_binding b
        ON b.unit_id=i.unit_id AND b.component_id=i.component_id JOIN work_attempt a ON a.id=i.attempt_id
        WHERE i.call_key=:k AND i.unit_id=:u AND a.lease_id=:l AND i.outcome IN ('SENT','PENDING')
        FOR UPDATE OF i"""),
        {"k": call, "u": row.unit, "l": lease},
    ).first()
    if not invocation:
        return
    route = invocation.limits
    if not (
        isinstance(reply, dict)
        and reply.get("model") == route["model"]
        and reply.get("version") == route["version"]
        and all(
            type(reply.get(k)) is int and 0 < reply[k] <= route[v]
            for k, v in (("input_tokens", "input_limit"), ("output_tokens", "output_limit"))
        )
    ):
        if attempt:
            end_attempt(db, attempt.id, "UNCONFIRMED")
            pending(db, row, call)
        return
    usage = {k: reply[k] for k in ("input_tokens", "output_tokens")}
    task = ai.run_row(db, row.ai_run_id)
    kind = "confirm" if invocation.outcome == "PENDING" else "settle"
    ai_billing.adjust(db, task, kind + ":" + str(call), kind, 0, call, reservation=row.step)
    for meter, n in usage.items():
        ai_billing.entry(
            db, task.id, str(call) + ":" + meter, "usage", call=call, meter=meter, qty=n
        )
    db.execute(
        text("""UPDATE invocation_log SET outcome='RECEIVED',usage=:usage,
        elapsed_ms=(extract(epoch FROM clock_timestamp()-sent_at)*1000)::int,finished_at=clock_timestamp()
        WHERE call_key=:k"""),
        {"usage": Jsonb(usage), "k": call},
    )
    if not attempt or attempt.expired or row.state != "RUNNING":
        if attempt:
            end_attempt(db, attempt.id, "DISCARDED")
        if row.state in ("PAUSED", "RUNNING", "PENDING_COST"):
            transition(db, row, "BLOCKED", "在途回复仅核账，已停止采纳，请重新预检")
        return
    try:
        op, packet, _ = verify(db, row)
        if "diagnostic" in reply:
            code, index = reply["diagnostic"], reply.get("index")
            if not isinstance(code, str) or code not in protocol.MESSAGES:
                raise ValueError
            if type(index) is not int or not 0 <= index < 100:
                index = None
            raise protocol.ProtocolError(code, index)
        out = roles.validate(packet, reply.get("output"))
        if row.phase == "followup" and row.purpose == "ARGUMENT":
            out = out | {
                "records": pipeline.filter_questions(packet["context"]["parts"], out["records"])
            }
    except (Problem, ValueError) as exc:
        end_attempt(db, attempt.id, "REJECTED")
        db.execute(text("UPDATE work_unit SET state='FAILED' WHERE id=:u"), {"u": row.unit})
        if isinstance(exc, Problem):
            transition(db, row, "STALE", "权限、依据或运行配置已变化，未采纳结果")
        elif isinstance(exc, protocol.ProtocolError):
            transition(db, row, "BLOCKED", exc.reason())
        elif isinstance(exc, roles.PrereadError) and exc.code in protocol.MESSAGES:
            transition(db, row, "BLOCKED", protocol.ProtocolError(exc.code, exc.index).reason())
        else:
            transition(db, row, "BLOCKED", "输出未通过结构、归属或引用核验")
        return
    store_output(op, row, attempt, out, reply.get("fixes", ()))


def tick(rt):
    with rt.db.begin() as db:
        job = claim(db)
    if not job:
        return False
    with rt.db.begin() as db:
        request = dispatch(db, *job)
    if request:
        call, packet, route, timeout = request
        try:
            reply = roles.generate(packet, route, timeout=timeout)
        except ValueError:
            reply = None
        with rt.db.begin() as db:
            finish(db, *job, call, reply)
    return True


async def loop(rt):
    while True:
        try:
            if os.getenv("CASEAXIS_ARGUMENTS") == "1" and await asyncio.to_thread(tick, rt):
                continue
        except Exception as exc:  # noqa: BLE001 只记录异常类别，下一次由租约恢复。
            LOG.warning("论证派发等待恢复 %s", type(exc).__name__)
        await asyncio.sleep(2)
