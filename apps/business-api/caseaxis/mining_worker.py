"""运行时从业务库重取获准片段。耗时工作只持有输入副本，不占用数据库连接。"""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from types import SimpleNamespace
from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import mining
from . import mining_engine as engine
from .access import manage, membership
from .organization import Workspace
from .protocol import Problem
from .team import ACTIONS

LOG = logging.getLogger("caseaxis")


def owner_workspace(db, row):
    actor = db.execute(
        text("""SELECT a.id uid, f.id mid FROM case_member m
        JOIN firm_member f ON f.id=m.membership_id AND f.firm_id=m.firm_id
        JOIN account a ON a.id=f.account_id
        JOIN firm org ON org.id=f.firm_id
        JOIN credential cred ON cred.account_id=a.id
        WHERE m.id=:member AND m.firm_id=:firm AND m.case_id=:cid
        AND m.active AND m.is_lead AND f.active AND a.active AND org.active
        AND cred.enabled AND f.can_lead"""),
        {"member": row.owner_id, "firm": row.firm_id, "cid": row.case_id},
    ).one_or_none()
    if not actor:
        raise Problem(404)
    op = Workspace(SimpleNamespace(db=db), "mining_job", {})
    op.scope = {"firm": row.firm_id, "mid": actor.mid, "uid": actor.uid, "viewer": row.owner_id}
    op.case = membership(op.ctx, op.scope, row.case_id, lock=True)
    manage(op.case)
    if op.case.member_id != row.owner_id:
        raise Problem(404)
    op.cid, op.viewer, op.manager = row.case_id, row.owner_id, True
    op.actions = list(ACTIONS)
    op.load()
    return op


def inputs(db, row):
    op = owner_workspace(db, row)
    plan, graph = mining.snapshot(op)
    if plan["version"] != row.version or [x["id"] for x in plan["sources"]] != row.source_ids:
        raise Problem(412)
    return plan["sources"], graph


def locked(db, ident):
    args = {"id": ident}
    row = db.execute(text("SELECT * FROM mining_run WHERE id=:id"), args).one_or_none()
    if not row or row.state != "RUNNING":
        return None
    # 与页面命令保持相同顺序，先案件再运行。撤权或换版使所有在途回执失效。
    try:
        sources, graph = inputs(db, row)
    except Problem:
        mining.stop(db, ident, "STALE")
        return None
    current = db.execute(
        text("""SELECT *,deadline<=now() AS expired
        FROM mining_run WHERE id=:id AND state='RUNNING' FOR UPDATE"""),
        args,
    ).one_or_none()
    if not current:
        return None
    return current, sources, graph


def missing(skill, ids, reason):
    return {
        "skill": skill,
        "status": "UNCOVERED",
        "findings": [],
        "covered": [],
        "uncovered": ids,
        "engine": "",
        "reason": reason,
    }


def finalize(db, row):
    results = (
        db.execute(
            text("""SELECT result FROM mining_branch
        WHERE run_id=:id ORDER BY phase,skill"""),
            {"id": row.id},
        )
        .scalars()
        .all()
    )
    if any(r is None for r in results):
        state, suggestions = "RUNNING", row.suggestions
    elif row.batch_id:
        state, suggestions = "REVIEW", row.suggestions
    else:
        suggestions = engine.suggest(results)
        state = "WAITING" if suggestions else "REVIEW"
    db.execute(
        text("""UPDATE mining_run SET revision=revision+1,state=:state,
        suggestions=:s WHERE id=:id"""),
        {"state": state, "s": Jsonb(suggestions), "id": row.id},
    )


def claim(db):
    if not mining.enabled(db):
        return None
    ident = db.scalar(
        text("""SELECT r.id FROM mining_run r
        WHERE r.state='RUNNING' AND EXISTS (SELECT 1 FROM mining_branch b
          WHERE b.run_id=r.id AND (b.status='QUEUED' OR
          (b.status='RUNNING' AND (b.lease_until<=now() OR r.deadline<=now()))))
        ORDER BY r.created_at LIMIT 1""")
    )
    if not ident or not (work := locked(db, ident)):
        return None
    row, sources, graph = work
    units = []
    for b in db.execute(
        text("""SELECT * FROM mining_branch WHERE run_id=:id AND
            (status='QUEUED' OR (status='RUNNING' AND (lease_until<=now() OR :expired)))
            ORDER BY skill FOR UPDATE"""),
        {"id": ident, "expired": row.expired},
    ).all():
        if row.expired or b.attempts >= 2:
            result = missing(b.skill, row.source_ids, "已达到时限或恢复次数上限。")
            db.execute(
                text("""UPDATE mining_branch SET status='UNCOVERED',lease=NULL,
                result=:result,finished_at=now() WHERE id=:b"""),
                {"b": b.id, "result": Jsonb(result)},
            )
            continue
        token = uuid4()
        lease = 210 if row.mode == "bge" and b.skill == "C06" else 45
        db.execute(
            text("""UPDATE mining_branch SET status='RUNNING',lease=:token,
            attempts=attempts+1, started_at=coalesce(started_at,now()),
            lease_until=least(now()+:seconds*interval '1 second',:deadline) WHERE id=:b"""),
            {"b": b.id, "token": token, "seconds": lease, "deadline": row.deadline},
        )
        task = None
        if b.phase == "SPECIAL":
            task = next(s for s in row.suggestions if s["skill"] == b.skill)
        units.append((b.id, token, b.skill, task))
    finalize(db, row)
    return row, sources, graph, units


def finish(db, run_id, unit, result):
    if not (work := locked(db, run_id)):
        return
    row, sources, _ = work
    key, token, skill, _ = unit
    if not engine.validate_result(result, sources, skill=skill):
        result = missing(skill, row.source_ids, "结果或引文校验未通过，本路未覆盖。")
    updated = db.execute(
        text("""UPDATE mining_branch SET status=:state,lease=NULL,
        finished_at=now(),result=:result WHERE id=:key AND run_id=:r
        AND status='RUNNING' AND lease=:t AND lease_until>clock_timestamp()"""),
        {"key": key, "r": row.id, "state": result["status"], "result": Jsonb(result), "t": token},
    )
    if updated.rowcount:
        finalize(db, row)


def tick(rt):
    with rt.db.begin() as db:
        batch = claim(db)
    if not batch:
        return False
    row, sources, graph, units = batch
    # 每路只取得原文和相应专项输入，初查之间没有结果共享通道。
    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="mining") as pool:
        jobs = {
            pool.submit(
                engine.analyze,
                skill,
                sources,
                question=row.question,
                mode=row.mode,
                graph=graph if skill == "C06" else None,
                followup=task,
            ): unit
            for unit in units
            for _, _, skill, task in [unit]
        }
        for future in as_completed(jobs):
            unit = jobs[future]
            try:
                result = future.result()
            except Exception as exc:  # noqa: BLE001 单路失败不丢弃其他分支，日志不含原文。
                LOG.warning("挖掘分支未完成 %s %s", unit[2], type(exc).__name__)
                result = None
            with rt.db.begin() as db:
                finish(db, row.id, unit, result)
    return True


async def loop(rt):
    while True:
        try:
            if await asyncio.to_thread(tick, rt):
                continue
        except Exception as exc:  # noqa: BLE001 暂时故障后由租约恢复。
            LOG.error("证据挖掘等待恢复 %s", type(exc).__name__)
        await asyncio.sleep(2)
