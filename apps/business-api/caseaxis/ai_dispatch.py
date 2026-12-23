"""AI 任务在业务库中的状态迁移。所有方法在短事务内执行，不在事务里等模型。"""

import random
from collections import Counter
from datetime import UTC, datetime
from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import ai
from . import ai_billing as billing
from .access import IN_TRASH
from .operations import digest

CAP = dict(zip(ai.POOLS, ("ocr", "asr", "L1", "L2", "rerank")))
MODEL = {
    "ocr": "qwen-vl-ocr",
    "asr": "paraformer-v2",
    "L1": "glm-5.3-flashx-legal",
    "L2": "deepseek-flash",
    "rerank": "qwen3-rerank",
    "embedding": "bge-m3",
}
LIFETIME = 45
CLOSED = ai.FINAL | {"BLOCKED"}


def eligible(db, run):
    if run.sample is None:
        if run.purpose != "PARSING":
            return "STALE"
        from .parse_jobs import valid_input

        if not valid_input(db, run):
            return "STALE"
    elif run.sample == "evidence-lab":
        from .agent_flow import valid

        if run.input_version != 1 or not valid(db, run):
            return "STALE"
    elif run.input_version != 1 or run.sample not in ai.SAMPLES:
        return "STALE"
    allowed = db.scalar(
        text(f"""SELECT 1 FROM case_member m JOIN case_file c ON c.id=m.case_id
        JOIN firm_member f ON f.id=c.lead_id JOIN account a ON a.id=f.account_id
        JOIN firm t ON t.id=c.firm_id
        WHERE m.firm_id=:firm_id AND m.case_id=:case_id AND m.id=:member_id AND m.active
        AND m.is_lead AND m.membership_id=f.id AND f.id=:actor_id AND f.active AND f.can_lead
        AND c.status='办理中' AND NOT {IN_TRASH}
        AND a.active AND t.active AND :expires_at>clock_timestamp()"""),
        dict(run._mapping),
    )
    if not run.active or not allowed:
        return "REVOKED"
    return None


def guard(db, run):
    if run.state in CLOSED or (run.sample is None and run.purpose != "PARSING"):
        return False
    reason = eligible(db, run)
    if reason:
        row = ai.stop(db, run, "BLOCKED", reason)
        ai.audit(db, row, "ai_progress", uuid4())
        return False
    return True


def outgoing(db):
    rows = db.execute(
        text("""SELECT o.id,u.run_id,u.pool,u.id AS unit_id
      FROM ai_outbox o JOIN work_unit u ON u.id=o.unit_id
      JOIN ai_run r ON r.id=u.run_id WHERE r.sample IS NOT NULL AND o.state IN ('ready','publishing','published') AND o.due_at<=clock_timestamp()
      AND u.state IN ('QUEUED','RETRYING') AND o.generation=u.active_attempt_no+1
      ORDER BY o.due_at LIMIT 32 FOR UPDATE OF o SKIP LOCKED""")
    ).all()
    sent = []
    for job in rows:
        run = ai.run_row(db, job.run_id)
        if not guard(db, run):
            continue
        db.execute(
            text("""UPDATE ai_outbox SET state='publishing',due_at=clock_timestamp()
                         +interval '15 seconds' WHERE id=:id"""),
            {"id": job.id},
        )
        db.execute(
            text("""UPDATE work_unit SET queued_at=clock_timestamp(),state='QUEUED'
                         WHERE id=:id"""),
            {"id": job.unit_id},
        )
        sent.append({"v": 1, "pool": job.pool, "event": str(job.id)})
    return sent


def confirmed(db, event):
    db.execute(
        text("""UPDATE ai_outbox SET state='published',due_at=clock_timestamp()+interval '1 minute'
        WHERE id=:id AND state='publishing' AND EXISTS (
            SELECT 1 FROM work_unit u JOIN ai_run r ON r.id=u.run_id
            WHERE u.id=ai_outbox.unit_id AND r.sample IS NOT NULL)"""),
        {"id": event},
    )


def delivered(db, event, pool):
    return bool(
        db.scalar(
            text("""UPDATE ai_outbox o SET state='relayed' FROM work_unit u
        JOIN ai_run r ON r.id=u.run_id AND r.sample IS NOT NULL
        WHERE o.id=:id AND u.id=o.unit_id AND u.pool=:p AND o.generation=u.active_attempt_no+1
        AND u.state='QUEUED' AND o.state IN ('publishing','published') RETURNING o.id"""),
            {"id": event, "p": pool},
        )
    )


def choose(items, active, now, weights, quotas):
    """先考虑配额、已有槽位、等待补偿，再按低负载案件和稳定就绪顺序选择。"""
    cases = Counter(x.case_id for x in active)
    firms = Counter(x.firm_id for x in active)
    ready = [x for x in items if firms[x.firm_id] < quotas.get(str(x.firm_id), 8)]
    competing = len({x.case_id for x in ready} | set(cases)) > 1

    def rank(item):
        waited = max(0, (now - item.ready_at).total_seconds())
        weight = max(1, weights.get(str(item.case_id), 1))
        return (
            firms[item.firm_id] / max(1, quotas.get(str(item.firm_id), 8)),
            cases[item.case_id] / weight,
            item.priority - int(waited // 15),
            item.ready_at,
            item.shard,
        )

    return min((x for x in ready if not competing or cases[x.case_id] < 4), key=rank, default=None)


def claim(db, slots=8, weights=None, quotas=None, coordinator=None, *, parsing=False):
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(501809)")):
        return None
    # v10 没有 purpose 列。v11 起保留原样本与解析的共享槽位，排除日常论证。
    has_purpose = db.scalar(text("SELECT to_regclass('public.parse_input') IS NOT NULL"))
    if parsing and not has_purpose:
        return None
    scope = "r.purpose IN ('SAMPLE','PARSING')" if has_purpose else "r.sample IS NOT NULL"
    active = db.execute(
        text(f"""SELECT r.case_id,r.firm_id FROM work_attempt a JOIN work_unit u
        ON a.unit_id=u.id JOIN ai_run r ON u.run_id=r.id WHERE a.ended_at IS NULL AND {scope}""")
    ).all()
    if coordinator is not None:
        slots = coordinator(slots, len(active))
    if len(active) >= min(8, slots):
        return None
    target = "r.purpose=:purpose" if has_purpose else "r.sample IS NOT NULL"
    items = db.execute(
        text(f"""SELECT o.id AS event,r.case_id,r.firm_id,u.* FROM ai_outbox o
      JOIN work_unit u ON u.id=o.unit_id JOIN ai_run r ON r.id=u.run_id
      WHERE {target} AND o.state='relayed' AND u.state='QUEUED'
      AND o.generation=u.active_attempt_no+1"""),
        {"purpose": "PARSING" if parsing else "SAMPLE"},
    ).all()
    job = choose(items, active, datetime.now(UTC), weights or {}, quotas or {})
    if not job:
        return None
    run = ai.run_row(db, job.run_id)
    if not guard(db, run):
        return None
    if not db.scalar(
        text("UPDATE ai_outbox SET state='claimed' WHERE id=:id AND state='relayed' RETURNING id"),
        {"id": job.event},
    ):
        return None
    number = db.scalar(
        text("""UPDATE work_unit SET state='RUNNING',active_attempt_no=active_attempt_no+1
                    WHERE id=:u RETURNING active_attempt_no"""),
        {"u": job.id},
    )
    lease = db.scalar(
        text("""INSERT INTO work_attempt(unit_id,attempt_no,state,lease_until)
            VALUES(:u,:n,'CLAIMED',clock_timestamp()+make_interval(secs=>:s)) RETURNING lease_id"""),
        {"u": job.id, "n": number, "s": LIFETIME},
    )
    if run.state != "RUNNING":
        ai.change(db, run.id, "RUNNING")
    return str(lease)


def current(db, lease):
    ident = db.scalar(
        text("""SELECT u.run_id FROM work_attempt a JOIN work_unit u ON u.id=a.unit_id
                     WHERE a.lease_id=:l"""),
        {"l": lease},
    )
    if not ident:
        return None, None
    run = ai.run_row(db, ident)
    job = db.execute(
        text("""SELECT u.*,a.id AS attempt,a.state AS phase,
         a.lease_until<=clock_timestamp() AS expired FROM work_attempt a JOIN work_unit u
         ON u.id=a.unit_id AND u.active_attempt_no=a.attempt_no
         WHERE a.lease_id=:l AND a.ended_at IS NULL FOR UPDATE OF a,u"""),
        {"l": lease},
    ).first()
    return run, job


def ready(db, lease):
    run, job = current(db, lease)
    if not job or run.sample is None or job.expired or job.phase != "CLAIMED" or not guard(db, run):
        return None
    return "local" if run.sample == "local" else "simulation"


def begin(db, lease, version=None):
    run, job = current(db, lease)
    if not job or run.sample is None or job.expired or job.phase != "CLAIMED" or not guard(db, run):
        return None
    if run.sample == "evidence-lab":
        from .agent_flow import check_packet, reject_input

        if not check_packet(db, run, job):
            reject_input(db, run, job)
            return None
    if version is not None and run.sample != "local":
        return None
    if version == "missing":
        ai.audit(db, ai.stop(db, run, "BLOCKED", "CONFIG"), "ai_progress", uuid4())
        return None
    budget = billing.accounts(db, run)
    available = db.scalar(
        text("""SELECT count(*) FROM (
         SELECT account_id FROM budget_hold WHERE run_id=:id GROUP BY account_id
         HAVING sum(remaining-pending)>0) AS held"""),
        {"id": run.id},
    )
    if (available != 3 or any(row.reserved <= 0 for row in budget)) and run.sample != "local":
        ai.audit(db, ai.stop(db, run, "BLOCKED", "BUDGET"), "ai_progress", uuid4())
        return None
    cap = "embedding" if run.sample == "local" else CAP[job.pool]
    model = MODEL[cap]
    mode = "local" if cap == "embedding" else "simulation"
    params = {
        "u": job.id,
        "a": job.attempt,
        "model": model,
        "cap": cap,
        "run": run.id,
        "mode": mode,
        "version": "agent-lab-v1" if run.sample == "evidence-lab" else version or "v05.1",
        "tariff": Jsonb(
            {
                "currency": "SIM" if run.sample == "evidence-lab" else "CNY",
                "rate": "0",
                "unit": "call",
                "provider": mode,
            }
        ),
    }
    db.execute(
        text("""INSERT INTO component_version(model,version,environment,tariff)
        VALUES(:model,:version,:mode,:tariff) ON CONFLICT DO NOTHING"""),
        params,
    )
    params["v"] = db.scalar(
        text("""SELECT id FROM component_version WHERE model=:model
                           AND version=:version AND environment=:mode"""),
        params,
    )
    db.execute(
        text("""INSERT INTO execution_binding(unit_id,component_id,policy,limits)
        VALUES(:u,:v,'v05-local',:limits) ON CONFLICT DO NOTHING"""),
        dict(params, limits=Jsonb({"sample": run.sample, "expires": run.expires_at.isoformat()})),
    )
    db.execute(text("UPDATE work_attempt SET state='STARTED' WHERE id=:a"), params)
    db.execute(text("UPDATE work_unit SET sends=sends+1 WHERE id=:u"), params)
    call = db.scalar(
        text("""INSERT INTO invocation_log
        (run_id,unit_id,attempt_id,component_id,model,capability,mode,outcome,sent_at)
        VALUES(:run,:u,:a,:v,:model,:cap,:mode,'started',clock_timestamp()) RETURNING call_key"""),
        params,
    )
    return {"call": str(call), "capability": cap, "model": model, "mode": mode}


def heartbeat(db, lease, *, parsing=False):
    run, job = current(db, lease)
    if run and getattr(run, "purpose", "SAMPLE") != ("PARSING" if parsing else "SAMPLE"):
        return False
    if not job or job.expired or not guard(db, run):
        return False
    db.execute(
        text("""UPDATE work_attempt SET lease_until=clock_timestamp()+make_interval(secs=>:s)
                    WHERE id=:a"""),
        {"a": job.attempt, "s": LIFETIME},
    )
    return True


def late_usage(db, lease, report):
    """旧代次不能生效，仅补录真实观测到的本地或模拟用量。"""
    if not report or not report.get("usage"):
        return
    row = db.execute(
        text("""UPDATE invocation_log i SET outcome='late',
        finished_at=clock_timestamp(),usage=:usage,elapsed_ms=:elapsed,
        error_code=coalesce(i.error_code,a.reason,'STALE') FROM work_attempt a
        WHERE i.attempt_id=a.id AND a.lease_id=:l AND i.call_key=:c
        AND EXISTS (SELECT 1 FROM ai_run r WHERE r.id=i.run_id AND r.sample IS NOT NULL)
        AND i.model=:m AND i.mode IN ('simulation','local')
        AND (i.outcome='started' OR (i.outcome='failed' AND i.error_code='TIMEOUT'))
        AND i.usage='{}'::jsonb AND a.ended_at IS NOT NULL RETURNING i.run_id,i.call_key"""),
        {
            "l": lease,
            "c": report["call"],
            "m": report["model"],
            "usage": Jsonb(report["usage"]),
            "elapsed": report["elapsed_ms"],
        },
    ).first()
    if row:
        for meter, value in report["usage"].items():
            billing.entry(
                db,
                row.run_id,
                f"{row.call_key}:{meter}",
                "usage",
                call=row.call_key,
                meter=meter,
                qty=value,
            )
        from .agent_flow import refresh_initial

        refresh_initial(db, row, report)


def finish(db, lease, report=None, *, expired=False):
    run, job = current(db, lease)
    if run and run.sample is None:
        return False
    if job and job.expired and not expired:
        finish(db, lease, expired=True)
        late_usage(db, lease, report)
        return False
    if not job or job.expired != expired or not guard(db, run):
        late_usage(db, lease, report)
        return False
    if not expired and job.phase != "STARTED":
        return False
    params = {"u": job.id, "a": job.attempt, "r": run.id}
    call = db.execute(text("SELECT * FROM invocation_log WHERE attempt_id=:a"), params).first()
    reason = "TIMEOUT" if expired else report["reason"]
    if call:
        if not expired and (report["call"] != str(call.call_key) or report["model"] != call.model):
            return False
        metrics = {} if expired else report["usage"]
        db.execute(
            text("""UPDATE invocation_log SET outcome=:outcome,finished_at=clock_timestamp(),
               error_code=:err,usage=:usage,elapsed_ms=:elapsed WHERE call_key=:id"""),
            {
                "outcome": "failed" if reason else "ok",
                "err": reason,
                "usage": Jsonb(metrics),
                "elapsed": 0 if expired else report["elapsed_ms"],
                "id": call.call_key,
            },
        )
        for metric, value in metrics.items():
            billing.entry(
                db,
                run.id,
                f"{call.call_key}:{metric}",
                "usage",
                call=call.call_key,
                meter=metric,
                qty=value,
            )
    if run.sample == "evidence-lab" and expired and call:
        # 已执行但缺少回执。保留待核占用，不允许自动重投。
        billing.adjust(db, run, "missing:" + str(call.call_key), "pending", 1, call.call_key)
        ai.audit(db, ai.stop(db, run, "BLOCKED", "PENDING_COST"), "ai_progress", uuid4())
        return True
    if reason == "CONFIG":
        ai.audit(db, ai.stop(db, run, "BLOCKED", "CONFIG"), "ai_progress", uuid4())
        return True
    limit = 4 if job.pool == ai.POOLS[4] else 3
    retry = reason in ("TIMEOUT", "UNAVAILABLE") and job.sends < limit
    state = "SUCCEEDED" if not reason else ("RETRYING" if retry else "FAILED")
    db.execute(
        text("""UPDATE work_attempt SET ended_at=clock_timestamp(),state=:s,reason=:reason
        WHERE id=:a"""),
        dict(params, s=state, reason=reason),
    )
    if retry:
        delay = 2 ** min(5, max(0, job.active_attempt_no - 1)) + random.random()
        db.execute(text("""UPDATE work_unit SET state='RETRYING' WHERE id=:u"""), params)
        db.execute(
            text("""INSERT INTO ai_outbox(unit_id,generation,due_at)
            VALUES(:u,:gen,clock_timestamp()+make_interval(secs=>:seconds))"""),
            dict(params, gen=job.active_attempt_no + 1, seconds=delay),
        )
        ai.change(db, run.id, "RETRYING", reason)
        return True
    accepted = None
    quality = "PASSED"
    if run.sample == "evidence-lab":
        from .agent_flow import record

        quality = record(db, run, job, reason)
    if reason:
        db.execute(
            text(
                "INSERT INTO ai_dead_letter(unit_id,reason) VALUES(:u,:why) ON CONFLICT DO NOTHING"
            ),
            dict(params, why=reason),
        )
    else:
        accepted = db.scalar(
            text("""INSERT INTO work_result(unit_id,attempt_id,digest,execution_status,quality_status)
         VALUES(:u,:a,:d,'SUCCEEDED',:q) RETURNING id"""),
            dict(params, d=digest(report), q=quality),
        )
    db.execute(
        text("""UPDATE work_unit SET state=:s,finished_at=clock_timestamp(),
                    accepted_result_id=:result WHERE id=:u"""),
        dict(params, result=accepted, s=state),
    )
    if accepted:
        db.execute(
            text("""UPDATE work_unit u SET state='QUEUED',ready_at=clock_timestamp()
          WHERE u.run_id=:r AND u.state='WAITING' AND NOT EXISTS
          (SELECT 1 FROM work_input i JOIN work_unit d ON d.id=i.upstream_id
             WHERE i.unit_id=u.id AND d.accepted_result_id IS NULL)"""),
            params,
        )
        ai.enqueue(db, run.id)
    if run.sample == "evidence-lab":
        from .agent_flow import finish_stage

        finish_stage(db, run, job, reason)
        return True
    counts = Counter(db.scalars(text("SELECT state FROM work_unit WHERE run_id=:r"), params))
    if counts["SUCCEEDED"] + counts["FAILED"] == run.total:
        state = (
            "SUCCEEDED"
            if not counts["FAILED"]
            else ("PARTIAL_SUCCESS" if counts["SUCCEEDED"] else "FAILED")
        )
        billing.adjust(db, run, "finish", "release")
    elif (
        counts["WAITING"]
        and sum(counts[k] for k in ("SUCCEEDED", "FAILED", "WAITING")) == run.total
    ):
        state = "BLOCKED"
        reason = "DEPENDENCY"
        billing.adjust(db, run, "dependency", "release")
    else:
        state = "RUNNING"
    current_run = ai.change(db, run.id, state, reason or ("QUALITY" if counts["FAILED"] else None))
    ai.audit(db, current_run, "ai_progress", uuid4())
    return True


def recover(db):
    leases = db.scalars(
        text("""SELECT lease_id FROM work_attempt a JOIN work_unit u ON u.id=a.unit_id JOIN ai_run r ON r.id=u.run_id WHERE r.sample IS NOT NULL AND ended_at IS NULL
                  AND lease_until<=clock_timestamp() ORDER BY lease_until LIMIT 32""")
    ).all()
    return sum(finish(db, x, expired=True) for x in leases)
