"""隔离演练的业务事务。图输出只有阶段与技能编号，提交由当前案的授权决定。"""

import os
from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import agent_graph as graph
from . import agent_registry as reg
from . import ai
from . import ai_billing as billing
from .access import IN_TRASH
from .operations import digest
from .protocol import Problem

SAMPLE = "evidence-lab"
LIMIT = 8


def enabled(name):
    return name.startswith("caseaxis_test_") and os.getenv("CASEAXIS_AGENT_LAB") == "1"


def plan(case, member):
    return {
        "case": str(case),
        "member": str(member),
        "version": graph.VERSION,
        "registry": reg.validate(),
        "sources": digest(reg.manifest()),
        "scope": "借款是否实际交付，差额是否有其他付款依据",
        "skills": list(graph.INITIAL),
        "estimate": 6,
        "limit": LIMIT,
        "timeout": 180,
    }


def flow(db, rid):
    return db.execute(text("SELECT * FROM agent_flow WHERE run_id=:id"), {"id": rid}).one()


def valid(db, run):
    if not enabled(db.engine.url.database):
        return False
    f = flow(db, run.id)
    if f.graph_version != graph.VERSION or f.plan != plan(run.case_id, run.member_id):
        return False
    pack = db.scalar(
        text("""SELECT manifest FROM retrieval_pack WHERE id=:p AND firm_id=:f
                AND case_id=:c AND owner_id=:m"""),
        {"p": f.pack_id, "f": run.firm_id, "c": run.case_id, "m": run.member_id},
    )
    return pack == reg.manifest()


def event(db, rid, seq, kind, details):
    db.execute(
        text("""INSERT INTO agent_event(run_id,seq,event,details)
        VALUES(:r,:s,:k,:d)"""),
        {"r": rid, "s": seq, "k": kind, "d": Jsonb(details)},
    )


def register_units(db, run, phase, skills, upstream):
    for idx, skill in enumerate(skills):
        packet = reg.packet(run.id, skill, phase, upstream)
        unit = db.scalar(
            text("""INSERT INTO work_unit(run_id,pool,shard,stage,priority,mandatory,state)
            VALUES(:r,'mining:agent',:i,:phase,:priority,true,'QUEUED') RETURNING id"""),
            {"r": run.id, "i": idx, "phase": phase, "priority": min(idx, 3)},
        )
        db.execute(
            text("""INSERT INTO work_input(unit_id,run_id,position,digest)
              VALUES(:u,:r,0,:d)"""),
            {"u": unit, "r": run.id, "d": digest(packet)},
        )
        db.execute(
            text("""INSERT INTO agent_branch(run_id,unit_id,skill,phase,packet)
            VALUES(:r,:u,:k,:p,:b)"""),
            {"r": run.id, "u": unit, "k": skill, "p": phase, "b": Jsonb(packet)},
        )
    ai.enqueue(db, run.id)


def start(db, params, signature, key, rid):
    name = db.engine.url.database
    if not enabled(name):
        raise Problem(404)
    member = ai.principal(db, params, params["cid"])
    frozen = plan(params["cid"], member)
    target = f"agent/{params['cid']}/{member}"
    fp = digest([signature])
    previous = ai.replay(db, params, "ai_submit", target, key, fp)
    if previous:
        original = ai.run_row(db, previous["run_id"])
        if (
            not original.active
            or not valid(db, original)
            or not db.scalar(
                text("SELECT expires_at>clock_timestamp() FROM ai_run WHERE id=:r"),
                {"r": original.id},
            )
        ):
            raise Problem(404)
        return previous
    if signature != digest(frozen):
        raise Problem(412)
    run = db.execute(
        text("""INSERT INTO ai_run(firm_id,case_id,actor_id,member_id,sample,input_version,total,state,expires_at)
        VALUES(:firm,:cid,:mid,:member,:sample,1,6,'PENDING',now()+interval '48 hours') RETURNING *"""),
        dict(params, sample=SAMPLE, member=member),
    ).one()
    if not billing.reserve(db, run, 6, defaults=(1000, 100, LIMIT), key=run.id):
        raise Problem(409, "QUOTA_EXCEEDED")
    pack = db.scalar(
        text("""INSERT INTO retrieval_pack(firm_id,case_id,owner_id,manifest)
        VALUES(:firm,:cid,:member,:pack) RETURNING id"""),
        dict(params, member=member, pack=Jsonb(reg.manifest())),
    )
    thread = uuid4()
    result = graph.step(name, thread, graph.VERSION, 0)
    db.execute(
        text("""INSERT INTO agent_flow(firm_id,case_id,run_id,pack_id,thread_id,graph_version,plan,deadline)
        VALUES(:firm,:cid,:r,:p,:t,:v,:plan,now()+interval '180 seconds')"""),
        dict(params, r=run.id, p=pack, t=thread, v=graph.VERSION, plan=Jsonb(frozen)),
    )
    register_units(db, run, "INITIAL", result["branches"], [])
    event(db, run.id, 0, "INITIAL", {"skills": result["branches"]})
    return ai.audit(db, ai.change(db, run.id, "QUEUED"), "ai_submit", rid, key, target, fp)


def check_packet(db, run, job):
    b = db.execute(
        text("""SELECT b.*,i.digest FROM agent_branch b JOIN work_input i
                         ON i.unit_id=b.unit_id AND i.run_id=b.run_id
                         WHERE b.unit_id=:u AND b.run_id=:r"""),
        {"u": job.id, "r": run.id},
    ).one()
    if b.skill not in reg.ACTIVE or reg.SKILLS[b.skill]["version"] != reg.RELEASE:
        return None
    upstream = [] if b.phase == "INITIAL" else permitted_upstream(db, run.id)
    expected = reg.packet(run.id, b.skill, b.phase, upstream)
    return b.packet if b.packet == expected and digest(expected) == b.digest else None


def permitted_upstream(db, rid):
    return [
        str(u)
        for u in db.scalars(
            text("""SELECT unit_id FROM agent_branch WHERE run_id=:r
        AND phase='INITIAL' AND quality='PASSED' AND skill IN ('C05','C11') ORDER BY skill"""),
            {"r": rid},
        )
    ]


def reject_input(db, run, job):
    params = {"a": job.attempt, "u": job.id}
    db.execute(
        text("""UPDATE work_attempt SET ended_at=clock_timestamp(),state='FAILED',
               reason='STALE' WHERE id=:a"""),
        params,
    )
    db.execute(
        text("""UPDATE work_unit SET state='FAILED',finished_at=clock_timestamp()
               WHERE id=:u"""),
        params,
    )
    record(db, run, job, "STALE")
    finish_stage(db, run, job, "STALE")


def record(db, run, job, reason, *, late=False):
    packet = check_packet(db, run, job)
    answer = None
    quality = "UNCOVERED"
    if packet and not reason:
        sources = reg.manifest()["sources"]
        try:
            result = reg.simulate(packet, {k: sources[k] for k in packet["sources"]})
            if (
                result.get("status") == "EMPTY"
                and result.get("searched") == packet["sources"]
                and result.get("complete") is True
            ):
                quality = "EMPTY"
            elif result.get("status") == "MISSING":
                quality = "MISSING"
            elif reg.check(packet, result):
                answer = result
                quality = "PASSED"
            else:
                quality = "REJECTED"
        except ValueError:
            quality = "REJECTED"
    db.execute(
        text("""UPDATE agent_branch SET finding=:answer,quality=:q
        WHERE run_id=:r AND unit_id=:u AND quality=:previous"""),
        {
            "answer": Jsonb(answer) if answer else None,
            "q": quality,
            "r": run.id,
            "u": job.id,
            "previous": "UNCOVERED" if late else "PENDING",
        },
    )
    return quality


def refresh_initial(db, receipt, report):
    """仅接收截止封存时尚未过租、与当前尝试一致的回执。已决定时只保留计量。"""
    from .ai_dispatch import eligible

    run = ai.run_row(db, receipt.run_id)
    if (
        run.sample != SAMPLE
        or run.state != "WAITING"
        or report.get("reason")
        or not enabled(db.engine.url.database)
    ):
        return
    f = flow(db, run.id)
    if f.phase != "APPROVAL" or eligible(db, run):
        return
    job = db.execute(
        text("""SELECT u.id,a.id AS attempt FROM work_unit u
        JOIN work_attempt a ON a.unit_id=u.id AND a.attempt_no=u.active_attempt_no
        JOIN invocation_log i ON i.attempt_id=a.id
        JOIN agent_branch b ON b.unit_id=u.id
        WHERE i.call_key=:call AND u.run_id=:r AND a.reason='TIMEOUT'
        AND a.lease_until>clock_timestamp() AND b.phase='INITIAL' AND b.quality='UNCOVERED'
        AND u.accepted_result_id IS NULL AND u.state='FAILED'"""),
        {"r": run.id, "call": receipt.call_key},
    ).first()
    if not job or not check_packet(db, run, job):
        return
    quality = record(db, run, job, None, late=True)
    billing.adjust(db, run, f"confirmed:{receipt.call_key}", "confirm", 1, receipt.call_key)
    result = db.scalar(
        text("""INSERT INTO work_result(unit_id,attempt_id,digest,execution_status,quality_status)
           VALUES(:u,:a,:d,'SUCCEEDED',:q) RETURNING id"""),
        {"u": job.id, "a": job.attempt, "d": digest(report), "q": quality},
    )
    db.execute(
        text("""UPDATE work_unit SET state='SUCCEEDED',accepted_result_id=:result,
               finished_at=clock_timestamp() WHERE id=:u"""),
        {"u": job.id, "result": result},
    )
    db.execute(
        text("UPDATE work_attempt SET state='SUCCEEDED',reason=NULL WHERE id=:a"),
        {"a": job.attempt},
    )
    rows = db.execute(text("SELECT * FROM agent_branch WHERE run_id=:r"), {"r": run.id})
    updated = targets(rows)
    db.execute(
        text("UPDATE agent_flow SET targets=:t WHERE run_id=:r"), {"t": Jsonb(updated), "r": run.id}
    )
    current = ai.change(db, run.id, "WAITING")
    event(db, run.id, -current.revision - 1, "REFRESH", {"unit": str(job.id), "targets": updated})
    ai.audit(db, current, "ai_progress", uuid4())


def targets(branches):
    ok = {
        b.skill
        for b in branches
        if b.quality == "PASSED"
        and b.finding
        and b.finding.get("hypothesis")
        and b.finding.get("refs")
        and b.phase == "INITIAL"
    }
    if {"C11", "C05"} <= ok:
        return list(reg.QUESTIONS)
    return []


def finish_stage(db, run, job, reason):
    if not reason:
        # 每个成功合成分支使用一个演练单位，真实调用费用保持为零。
        call = db.scalar(
            text("SELECT call_key FROM invocation_log WHERE attempt_id=:a"), {"a": job.attempt}
        )
        billing.adjust(db, run, f"unit:{job.id}", "settle", 1, call)
    if not db.scalar(
        text("""SELECT count(*) FROM work_unit WHERE run_id=:r
                            AND state NOT IN ('SUCCEEDED','FAILED')"""),
        {"r": run.id},
    ):
        state = "WAITING"
    else:
        state = "RUNNING"
    ai.audit(db, ai.change(db, run.id, state, reason), "ai_progress", uuid4())


def advance(db, run):
    from . import ai_dispatch

    if not ai_dispatch.guard(db, run):
        return
    f = flow(db, run.id)
    params = {"r": run.id, "g": f.generation}
    if f.phase not in ("INITIAL", "FOLLOWUP", "DECIDED"):
        return
    rows = db.execute(
        text("SELECT * FROM agent_branch WHERE run_id=:r ORDER BY phase,skill"), params
    ).all()
    if any(b.quality == "PENDING" for b in rows):
        if not db.scalar(
            text("SELECT deadline<=clock_timestamp() FROM agent_flow WHERE run_id=:r"), params
        ):
            return
        # 汇总时限到达即封存未完成项，迟到的用量仍交给原对账流程。
        ai.stop(db, run, "WAITING", "TIMEOUT")
        db.execute(
            text("""UPDATE work_unit SET state='FAILED',finished_at=clock_timestamp()
            WHERE run_id=:r AND state='WAITING'"""),
            params,
        )
        db.execute(
            text("""UPDATE agent_branch SET quality='UNCOVERED'
            WHERE run_id=:r AND quality='PENDING'"""),
            params,
        )
    signal = {}
    if f.phase == "INITIAL":
        signal = {"targets": targets(rows)}
    elif f.phase == "DECIDED":
        signal = {"choice": f.decision}
        if f.decision == "approve":
            batch = uuid4()
            if not billing.reserve(db, run, len(f.targets), key=batch):
                ai.audit(db, ai.change(db, run.id, "BLOCKED", "BUDGET"), "ai_progress", uuid4())
                return
    state = graph.step(db.engine.url.database, f.thread_id, f.graph_version, f.seq + 1, signal)
    phase = state["phase"]
    if (f.phase == "INITIAL" and state["targets"] != signal["targets"]) or (
        f.phase == "DECIDED" and state["choice"] != f.decision
    ):
        raise ValueError("已保存的图指令不匹配")
    if phase == "FOLLOWUP":
        if state["branches"] != f.targets or f.batch_id or not f.targets:
            raise ValueError("专项清单冲突")
        db.execute(
            text("UPDATE agent_flow SET batch_id=:batch WHERE run_id=:r"), dict(params, batch=batch)
        )
        db.execute(
            text("UPDATE ai_run SET total=total+:n WHERE id=:r"), dict(params, n=len(f.targets))
        )
        register_units(db, run, phase, f.targets, permitted_upstream(db, run.id))
        next_state = "QUEUED"
    else:
        billing.adjust(db, run, f"release:{phase}", "release")
        next_state = "WAITING"
        if phase == "REVIEW":
            next_state = (
                "SUCCEEDED"
                if all(b.quality in ("PASSED", "EMPTY") for b in rows)
                else (
                    "PARTIAL_SUCCESS"
                    if any(b.quality in ("PASSED", "EMPTY") for b in rows)
                    else "FAILED"
                )
            )
    updated = db.execute(
        text("""UPDATE agent_flow SET phase=:phase,seq=:seq,targets=:targets,
        deadline=clock_timestamp()+interval '180 seconds',generation=generation+1
        WHERE run_id=:r AND generation=:g RETURNING generation"""),
        dict(params, phase=phase, seq=state["sequence"], targets=Jsonb(state["targets"])),
    ).first()
    if not updated:
        raise ValueError("运行版本已变更")
    event(db, run.id, state["sequence"], phase, signal)
    ai.audit(
        db,
        ai.change(
            db,
            run.id,
            next_state,
            "QUALITY" if next_state in ("FAILED", "PARTIAL_SUCCESS") else None,
        ),
        "ai_progress",
        uuid4(),
    )


def recover(db):
    if not enabled(db.engine.url.database):
        return
    rows = db.execute(
        text(f"""SELECT r.* FROM ai_run r JOIN agent_flow f ON r.id=f.run_id
        WHERE r.state IN ('WAITING','RUNNING','QUEUED','RETRYING') AND
        ((r.state='WAITING' AND f.phase!='APPROVAL') OR
        (f.phase IN ('INITIAL','FOLLOWUP') AND f.deadline<=now()) OR r.expires_at<=now()
        OR NOT EXISTS (SELECT 1 FROM case_member m JOIN case_file c ON m.case_id=c.id
            JOIN firm_member fm ON fm.id=c.lead_id JOIN account a ON a.id=fm.account_id
            JOIN firm t ON t.id=c.firm_id
            WHERE m.id=r.member_id AND m.active AND m.is_lead AND c.lead_id=r.actor_id AND c.status='办理中'
            AND fm.active AND fm.can_lead AND a.active AND t.active AND r.active AND NOT {IN_TRASH}))
        ORDER BY r.updated_at LIMIT 8 FOR UPDATE OF r SKIP LOCKED""")
    ).all()
    for run in rows:
        try:
            with db.begin_nested():
                advance(db, run)
        except ValueError:
            ai.audit(db, ai.stop(db, run, "BLOCKED", "CONFIG"), "ai_progress", uuid4())


def decide(db, params, run, body, key, rid, revision):
    target = f"agent/{run.id}/decision"
    fp = digest([revision, body])
    old = ai.replay(db, params, "ai_resume", target, key, fp)
    if old:
        return old
    f = flow(db, run.id)
    if run.revision != revision:
        raise Problem(412)
    if run.state != "WAITING" or f.phase != "APPROVAL" or not valid(db, run):
        raise Problem(409, "STATE_CONFLICT")
    if body["choice"] not in ("approve", "skip") or body["summary"] != digest(
        [f.plan, f.targets, revision]
    ):
        raise Problem(412)
    db.execute(
        text("""UPDATE agent_flow SET phase='DECIDED',decision=:d WHERE run_id=:r"""),
        {"d": body["choice"], "r": run.id},
    )
    event(db, run.id, -1, "DECIDED", {"choice": body["choice"], "summary": body["summary"]})
    return ai.audit(db, ai.change(db, run.id, "WAITING"), "ai_resume", rid, key, target, fp)


def review(db, params, run, body, key, rid, revision):
    target = f"agent/{run.id}/review"
    fp = digest([revision, body])
    old = ai.replay(db, params, "ai_progress", target, key, fp)
    if old:
        return old
    if run.revision != revision:
        raise Problem(412)
    if flow(db, run.id).phase != "REVIEW" or not valid(db, run):
        raise Problem(409, "STATE_CONFLICT")
    if body["decision"] not in ("accept", "reject", "return") or body["reason"] not in (
        "已核对原文",
        "依据不足",
        "需要补证",
        "存在其他解释",
    ):
        raise Problem(400, "INVALID_INPUT")
    from .access import as_id

    found = db.scalar(
        text("""INSERT INTO agent_review(run_id,unit_id,revision,member_id,decision,reason)
        SELECT run_id,unit_id,:rev,:m,:d,:why FROM agent_branch
        WHERE run_id=:r AND unit_id=:u AND quality='PASSED' RETURNING unit_id"""),
        {
            "r": run.id,
            "u": as_id(body["unit_id"]),
            "m": run.member_id,
            "d": body["decision"],
            "rev": revision,
            "why": body["reason"],
        },
    )
    if not found:
        raise Problem(404)
    return ai.audit(
        db, ai.change(db, run.id, run.state, run.reason), "ai_progress", rid, key, target, fp
    )
