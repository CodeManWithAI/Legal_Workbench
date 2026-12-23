"""受理和状态变更都使用调用方的同一事务。生产环境不开放合成任务入口。"""

import os

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import ai_billing as billing
from .access import IN_TRASH
from .operations import digest
from .protocol import Problem

usage = billing.usage
POOLS = ("parse:ocr", "parse:asr", "extract:llm", "mining:agent", "research:rag")
SAMPLES = {
    "pools": POOLS,
    "single": (POOLS[2],),
    "six": (POOLS[3],) * 6,
    "blocked": (POOLS[2],),
    "local": (POOLS[4],),
    "chain": (POOLS[2], POOLS[3]),
}
FINAL = {"SUCCEEDED", "FAILED", "PARTIAL_SUCCESS", "CANCELLED"}


def run_row(db, run_id):
    return db.execute(text("SELECT * FROM ai_run WHERE id=:id FOR UPDATE"), {"id": run_id}).one()


def principal(db, scope, cid):
    if os.environ.get("CASEAXIS_AI_FIXTURES") != "1" or not db.scalar(
        text("SELECT current_database()")
    ).startswith("caseaxis_test_"):
        raise Problem(404)
    params = dict(scope, c=cid)
    db.execute(
        text("""SELECT id FROM case_file WHERE id=:c AND firm_id=:firm
               FOR NO KEY UPDATE"""),
        params,
    )
    member = db.scalar(
        text(f"""SELECT m.id FROM case_file c JOIN case_member m
        ON c.id=m.case_id AND m.membership_id=c.lead_id JOIN firm_member f
        ON f.id=m.membership_id JOIN account a ON a.id=f.account_id JOIN firm t ON t.id=c.firm_id
        WHERE c.id=:c AND c.firm_id=:firm AND c.status='办理中' AND NOT {IN_TRASH}
          AND m.active AND m.is_lead
          AND f.id=:mid AND f.can_lead AND f.active AND a.id=:uid AND a.active AND t.active"""),
        params,
    )
    if not member:
        raise Problem(404)
    return member


def replay(db, scope, action, target, key, fingerprint):
    row = db.execute(
        text("""SELECT body_digest,result_ref FROM case_audit
          WHERE firm_id=:firm AND actor_account_id=:uid AND action=:act AND target_key=:t
            AND write_key=:k AND outcome='ok'"""),
        dict(scope, act=action, t=target, k=key),
    ).first()
    if row and row.body_digest != fingerprint:
        raise Problem(409, "KEY_CONFLICT")
    return row.result_ref if row else None


def audit(db, run, action, rid, key=None, target=None, fingerprint=None):
    result = {"run_id": str(run.id), "state": run.state, "revision": run.revision}
    db.execute(
        text("""INSERT INTO case_audit(firm_id,case_id,actor_account_id,actor_member_id,
        actor_role,action,object_kind,object_id,request_id,outcome,details,write_key,target_key,
        body_digest,result_ref) SELECT :f,:c,account_id,id,:role,:act,'ai_run',:r,:req,'ok',
        :details,:k,:t,:fp,:result FROM firm_member WHERE id=:m AND firm_id=:f"""),
        {
            "f": run.firm_id,
            "c": run.case_id,
            "m": run.actor_id,
            "role": "lead" if key else "system",
            "act": action,
            "r": run.id,
            "req": rid,
            "k": key,
            "t": target,
            "fp": fingerprint,
            "details": Jsonb(
                {
                    "synthetic": run.sample is not None,
                    "state": run.state,
                    "revision": run.revision,
                    "reason": run.reason,
                    "input_version": run.input_version,
                    "member_id": str(run.member_id),
                }
            ),
            "result": Jsonb(result),
        },
    )
    return result


def change(db, run_id, state, reason=None):
    row = db.execute(
        text("""UPDATE ai_run SET revision=revision+1,state=:s,reason=:reason,
        completed=(SELECT count(*) FROM work_unit WHERE run_id=:id AND state='SUCCEEDED'),
        failed=(SELECT count(*) FROM work_unit WHERE run_id=:id AND state='FAILED'),
        updated_at=clock_timestamp() WHERE id=:id RETURNING *"""),
        {"id": run_id, "s": state, "reason": reason},
    ).one()
    db.execute(
        text("""INSERT INTO ai_run_event(run_id,seq,state,reason,completed,failed)
        VALUES(:id,:revision,:state,:reason,:completed,:failed)"""),
        dict(row._mapping),
    )
    return row


def enqueue(db, run_id):
    db.execute(
        text("""INSERT INTO ai_outbox(unit_id,generation)
        SELECT id,active_attempt_no+1 FROM work_unit WHERE run_id=:r AND state='QUEUED'
        ON CONFLICT DO NOTHING"""),
        {"r": run_id},
    )


def submit(db, scope, cid, sample, version, key, rid):
    member = principal(db, scope, cid)
    if not isinstance(sample, str) or sample not in SAMPLES or type(version) != int:
        raise Problem(400, "INVALID_INPUT")
    if version != 1:
        raise Problem(412)
    fp = digest([sample, version])
    path = f"{cid}/{member}"
    previous = replay(db, scope, "ai_submit", path, key, fp)
    if previous:
        if not db.scalar(
            text("""SELECT 1 FROM ai_run WHERE id=:r AND member_id=:m AND active
                   AND expires_at>now() AND input_version=:v"""),
            {"r": previous["run_id"], "m": member, "v": version},
        ):
            raise Problem(404)
        return previous
    pools = SAMPLES[sample]
    with db.begin_nested():
        run = db.execute(
            text("""INSERT INTO ai_run(firm_id,case_id,member_id,actor_id,sample,
             input_version,total,state) VALUES(:firm,:c,:m,:mid,:sample,:v,:n,'PENDING')
             RETURNING *"""),
            dict(scope, c=cid, m=member, sample=sample, v=version, n=len(pools)),
        ).one()
        # 试验账户以合成单位演算，不进入真实供应商流水。
        ok = billing.reserve(
            db,
            run,
            len(pools) if sample != "local" else 0,
            defaults=(1000, 100, 0 if sample == "blocked" else 10),
            key=run.id,
        )
        state = "QUEUED" if ok else "BLOCKED"
        previous_unit = None
        for index, pool in enumerate(pools):
            upstream = previous_unit if sample == "chain" else None
            unit = db.scalar(
                text("""INSERT INTO work_unit(run_id,pool,shard,stage,priority,mandatory,state)
                VALUES(:r,:pool,:idx,:sample,:priority,:mandatory,:s) RETURNING id"""),
                {
                    "r": run.id,
                    "pool": pool,
                    "idx": index,
                    "sample": sample,
                    "priority": min(index, 3),
                    "mandatory": index < 2,
                    "s": "WAITING" if upstream else state,
                },
            )
            db.execute(
                text("""INSERT INTO work_input(unit_id,run_id,position,digest,upstream_id)
              VALUES(:u,:r,0,:d,:p)"""),
                {"u": unit, "r": run.id, "d": digest([sample, version, index]), "p": upstream},
            )
            previous_unit = unit
        enqueue(db, run.id)
        run = change(db, run.id, state, None if ok else "BUDGET")
        return audit(db, run, "ai_submit", rid, key, path, fp)


def stop(db, run, state, reason):
    if run.sample is None and run.purpose != "PARSING":
        raise Problem(404)
    # 取消和撤权也要封存已开始的本地尝试。迟到输出永远不替换结果。
    if run.sample == "evidence-lab":
        # 截止、撤权和取消也可能早于网关回执。已计入待核的调用不能二次预占。
        calls = db.scalars(
            text("""SELECT i.call_key FROM invocation_log i
            JOIN work_attempt a ON i.attempt_id=a.id WHERE i.run_id=:r
            AND i.outcome='started' AND a.ended_at IS NULL
            AND NOT EXISTS(SELECT 1 FROM usage_entry e WHERE e.call_id=i.call_key
                AND e.event IN ('pending','settle','confirm','clear'))"""),
            {"r": run.id},
        ).all()
        for call in calls:
            billing.adjust(db, run, "missing:" + str(call), "pending", 1, call)
    if run.sample is None:
        for call in db.scalars(
            text("""UPDATE invocation_log SET finished_at=clock_timestamp(),
           elapsed_ms=greatest(0,extract(epoch FROM clock_timestamp()-sent_at)*1000)::int,
           outcome='stopped',error_code=:reason,usage=jsonb_build_object('calls',1)
           WHERE run_id=:r AND mode='local' AND finished_at IS NULL RETURNING call_key"""),
            {"reason": reason, "r": run.id},
        ):
            billing.entry(db, run.id, f"{call}:calls", "usage", call=call, meter="calls", qty=1)
    args = {"r": run.id, "s": state, "why": reason}
    db.execute(
        text("""UPDATE work_attempt SET ended_at=clock_timestamp(),state=:s,reason=:why
             WHERE ended_at IS NULL AND unit_id IN (SELECT id FROM work_unit WHERE run_id=:r)"""),
        args,
    )
    db.execute(
        text("""UPDATE ai_outbox SET state='closed' WHERE unit_id IN
            (SELECT id FROM work_unit WHERE run_id=:r)"""),
        args,
    )
    db.execute(
        text("""UPDATE work_unit SET state=:s WHERE run_id=:r AND
            state NOT IN ('SUCCEEDED','FAILED') AND (state!='WAITING' OR :s='CANCELLED')"""),
        args,
    )
    billing.adjust(db, run, f"release:{run.revision}", "release")
    return change(db, run.id, state, reason)


def control(db, scope, cid, run_id, action, revision, key, rid):
    member = principal(db, scope, cid)
    run = db.execute(
        text("""SELECT * FROM ai_run WHERE id=:r AND firm_id=:firm AND sample IS NOT NULL
                        AND case_id=:c AND member_id=:m AND active AND expires_at>now()
                        FOR UPDATE"""),
        dict(scope, r=run_id, c=cid, m=member),
    ).first()
    if not run or action not in ("cancel", "resume"):
        raise Problem(404)
    path = f"{cid}/{run_id}"
    fp = digest([str(run.id), action, revision])
    verb = "ai_" + action
    old = replay(db, scope, verb, path, key, fp)
    if old:
        return old
    if revision != run.revision:
        raise Problem(412)
    if run.state in FINAL or run.input_version != 1 or run.reason in ("REVOKED", "STALE"):
        raise Problem(409, "STATE_CONFLICT")
    with db.begin_nested():
        if action == "cancel":
            run = stop(db, run, "CANCELLED", "CANCELLED")
        elif run.sample == "evidence-lab":
            from .agent_flow import flow, valid

            if (
                run.state != "BLOCKED"
                or run.reason != "BUDGET"
                or flow(db, run.id).phase != "DECIDED"
                or not valid(db, run)
            ):
                raise Problem(409, "STATE_CONFLICT")
            run = change(db, run.id, "WAITING")
        else:
            if run.state != "BLOCKED" or run.reason == "DEPENDENCY":
                raise Problem(409, "STATE_CONFLICT")
            if run.reason == "PENDING_COST" or not billing.reserve(
                db, run, 0 if run.sample == "local" else run.total - run.completed - run.failed
            ):
                raise Problem(409, "QUOTA_EXCEEDED")
            db.execute(
                text("""UPDATE work_unit SET state='QUEUED',active_attempt_no=active_attempt_no+1
                WHERE run_id=:r AND state='BLOCKED'"""),
                {"r": run_id},
            )
            enqueue(db, run_id)
            run = change(db, run_id, "QUEUED")
        return audit(db, run, verb, rid, key, path, fp)
