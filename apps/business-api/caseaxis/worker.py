"""本机检查的可恢复租约。任务仅含对象引用，不在轮询中执行。"""

import asyncio
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from sqlalchemy import text

from . import inspection
from .vault import Vault, digest


def claim(rt):
    with rt.db.begin() as db:
        return db.execute(
            text("""UPDATE outbox_event SET state='running',attempts=attempts+1,
          revision=revision+1,due_at=now()+interval '2 minutes' WHERE id=(
           SELECT id FROM outbox_event WHERE kind='scan' AND state IN ('ready','running')
           AND due_at<=now() ORDER BY due_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
          RETURNING *""")
        ).one_or_none()


def audit(db, event, state, code):
    db.execute(
        text("""INSERT INTO case_audit(firm_id,case_id,actor_account_id,actor_member_id,
        actor_role,action,object_kind,object_id,request_id,outcome,reason_code,details)
        SELECT i.firm_id,i.case_id,f.account_id,f.id,'system','scan','intake_item',i.id,:rid,
        'ok',:code,jsonb_build_object('state',CAST(:state AS text)) FROM intake_item i
        JOIN intake_submission b ON i.submission_id=b.id JOIN case_member m ON b.uploader_id=m.id
        JOIN firm_member f ON f.id=m.membership_id WHERE i.id=:item"""),
        {"item": event.item_id, "rid": uuid4(), "state": state, "code": code},
    )


def finish(rt, event, result, stored=None):
    state, code = result
    args = {
        "c": event.case_id,
        "e": event.id,
        "r": event.revision,
        "i": event.item_id,
        "stage": event.object_key,
        "state": state,
        "code": code,
        "key": None,
        "version": None,
    }
    with rt.db.begin() as db:
        db.execute(text("SELECT id FROM case_file WHERE id=:c FOR NO KEY UPDATE"), args)
        if not db.scalar(
            text("""SELECT id FROM outbox_event WHERE id=:e AND revision=:r
             AND state='running' AND due_at>now() AND object_key=:stage FOR UPDATE"""),
            args,
        ):
            return False
        item = db.execute(
            text("""SELECT * FROM intake_item WHERE id=:i AND stage_key=:stage
            AND state='SECURITY_CHECK' AND blocked_at IS NULL FOR UPDATE"""),
            args,
        ).one_or_none()
        if not item:
            db.execute(text("UPDATE outbox_event SET state='cancelled' WHERE id=:e"), args)
            return False
        if state == "SECURITY_CHECK":
            db.execute(
                text("""UPDATE outbox_event SET state='ready',
                due_at=now()+least(attempts,10)*interval '30 seconds' WHERE id=:e"""),
                args,
            )
            if item.failure_code != code:
                db.execute(
                    text(
                        "UPDATE intake_item SET failure_code=:code,revision=revision+1 WHERE id=:i"
                    ),
                    args,
                )
                audit(db, event, state, code)
            return True
        if state == "ACCEPTED":
            args["version"] = publish(db, item, stored)
        elif stored:
            args["key"] = stored[0]
        db.execute(
            text("""UPDATE intake_item SET state=:state,failure_code=:code,revision=revision+1,
            stage_key=:key,file_version_id=:version WHERE id=:i"""),
            args,
        )
        db.execute(text("UPDATE outbox_event SET state='done' WHERE id=:e"), args)
        audit(db, event, state, code)
        return True


def process_one(rt):
    job = claim(rt)
    if not job:
        return False
    with rt.db.connect() as db:
        item = db.execute(text("SELECT * FROM intake_item WHERE id=:id"), {"id": job.item_id}).one()
    stored = None
    try:
        vault = Vault(rt)
        body = vault.read(job.object_key, None, item.size_bytes)
        if len(body) != item.size_bytes or digest(body) != item.sha256:
            result = ("FAILED", "HASH_MISMATCH")
        else:
            result = inspection.scan(body, item.original_name)
            if result[0] != "SECURITY_CHECK":
                stored = vault.put("original" if result[0] == "ACCEPTED" else "isolated", body)
    except Exception:  # noqa: BLE001 检查依赖故障必须保留待检状态
        result = ("SECURITY_CHECK", "STORAGE_UNAVAILABLE")
    finish(rt, job, result, stored)
    return True


async def loop(rt):
    import time

    from .cleanup import cleanup

    next_check = 0
    while True:
        try:
            if time.monotonic() >= next_check:
                next_check = time.monotonic() + 300
                await asyncio.to_thread(cleanup, rt)
            if await asyncio.to_thread(process_one, rt):
                continue
        except Exception as exc:  # noqa: BLE001 暂时故障不能终止恢复循环
            logging.getLogger("caseaxis").error("检查任务待恢复 %s", type(exc).__name__)
        await asyncio.sleep(2)


@asynccontextmanager
async def lifespan(app):
    from . import argument_worker, mining_worker, parse_jobs, retrieval_index

    parsing = asyncio.create_task(parse_jobs.loop(app.state.runtime))
    indexing = asyncio.create_task(retrieval_index.loop(app.state.runtime))
    job = asyncio.create_task(loop(app.state.runtime))
    mining = asyncio.create_task(mining_worker.loop(app.state.runtime))
    arguments = asyncio.create_task(argument_worker.loop(app.state.runtime))
    try:
        yield
    finally:
        job.cancel()
        parsing.cancel()
        indexing.cancel()
        mining.cancel()
        arguments.cancel()
        await asyncio.gather(job, parsing, indexing, mining, arguments, return_exceptions=True)


def publish(db, item, stored):
    key, version = stored
    args = {
        "f": item.firm_id,
        "c": item.case_id,
        "p": item.prior_item_id,
        "no": uuid4().hex,
        "sha": item.sha256,
        "size": item.size_bytes,
        "fmt": item.original_name.rsplit(".", 1)[1].lower(),
        "key": key,
        "version": version,
    }
    prior = db.execute(
        text("""SELECT v.id,v.file_id FROM file_version v JOIN intake_item i
          ON i.file_version_id=v.id WHERE i.id=:p AND i.case_id=:c"""),
        args,
    ).one_or_none()
    args["file"] = (
        prior.file_id
        if prior
        else db.scalar(
            text("""INSERT INTO file_record(firm_id,case_id,file_no)
        VALUES(:f,:c,:no) RETURNING id"""),
            args,
        )
    )
    args["prev"] = prior.id if prior else None
    args["id"] = db.scalar(
        text("""INSERT INTO file_version(firm_id,case_id,file_id,version_no,previous_id,
        sha256,size_bytes,detected_type) SELECT :f,:c,:file,coalesce(max(version_no),0)+1,:prev,:sha,:size,:fmt
        FROM file_version WHERE file_id=:file RETURNING id"""),
        args,
    )
    db.execute(
        text("""INSERT INTO object_asset(firm_id,case_id,file_version_id,object_key,object_version,scan_state)
       VALUES(:f,:c,:id,:key,:version,'ACCEPTED')"""),
        args,
    )
    return args["id"]
