"""持久化单件任务。模型推理期间不持有案件锁，发布前用租约和原文版本复核。"""

import asyncio
import logging
from hashlib import sha256

from sqlalchemy import text

from .access import IN_TRASH
from .retrieval_rank import terms, windows
from .retrieval_scope import SCOPE, enabled
from .retrieval_vector import Store, embed

CLAIM = """
UPDATE retrieval_job SET state='working',lease=clock_timestamp()+interval '6 minutes',
 revision=revision+1,updated_at=clock_timestamp()
WHERE id=(SELECT id FROM retrieval_job
 WHERE state='pending' OR (state='working' AND lease<clock_timestamp())
 ORDER BY updated_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
RETURNING id,firm_id AS firm,case_id AS cid,item_id,revision,requested_by
"""


def permitted(db, p):
    return db.scalar(
        text(f"""SELECT EXISTS(SELECT 1 FROM case_file c
      WHERE c.firm_id=:firm AND c.id=:cid AND NOT {IN_TRASH}
      AND (CAST(:requested_by AS uuid) IS NULL OR (c.status='办理中' AND EXISTS(
       SELECT 1 FROM case_member m JOIN firm_member f ON f.id=m.membership_id
       WHERE m.id=:requested_by AND m.case_id=c.id AND m.active AND m.is_lead AND f.active
       AND f.can_lead AND f.id=c.lead_id))))"""),
        p,
    )


def finish(db, p, state, reason=None):
    db.execute(
        text("""UPDATE retrieval_job SET state=:state,reason=:reason,lease=NULL,
        updated_at=clock_timestamp() WHERE id=:id AND revision=:revision"""),
        dict(p, state=state, reason=reason),
    )


def snapshot(db, p):
    result = {}
    for row in db.execute(text(SCOPE), p):
        for offset, value in windows(row.payload["quote"]):
            key = sha256(
                f"v1/{row.item}/{row.file_version_id}/{row.id}/{offset}/{value}".encode()
            ).hexdigest()
            result[key] = (row.id, row.layer, offset, value)
    return result


def process_one(rt):
    with rt.db.begin() as db:
        if not enabled(db):
            return False
        job = db.execute(text(CLAIM)).mappings().first()
        if not job:
            return False
        p = dict(job, docs=[job.item_id])
        if not permitted(db, p):
            finish(db, p, "skipped", "案件或发起权限已变化")
            return True
        wanted = snapshot(db, p)
        saved = dict(
            db.execute(
                text("SELECT vector_key,model FROM retrieval_window WHERE item_id=:item_id"), p
            ).all()
        )
    store = Store(rt.db.url.database)
    obsolete = list(saved.keys() - wanted.keys())
    models = {}
    error = None
    try:
        if wanted or obsolete:
            store.ensure()
        if wanted:
            version, _ = embed(["索引版本"])
            present = store.existing([k for k in wanted if saved.get(k) == version])
            missing = [k for k in wanted if k not in present]
            for start in range(0, len(missing), 24):
                keys = missing[start : start + 24]
                actual, vectors = embed([wanted[k][3] for k in keys])
                if actual != version:
                    raise ValueError()
                with rt.db.begin() as db:
                    if not db.scalar(
                        text("SELECT id FROM retrieval_job WHERE id=:id AND revision=:revision"), p
                    ):
                        return True
                    if not permitted(db, p) or wanted != snapshot(db, p):
                        finish(db, p, "skipped", "范围已变化")
                        return True
                store.put(keys, vectors)
                models.update(dict.fromkeys(keys, version))
        store.remove([k for k in obsolete if saved[k]])
    except Exception as exc:  # noqa: BLE001 离线组件故障仍发布可用的关键词索引
        logging.getLogger("caseaxis").warning("向量索引待重试 %s", type(exc).__name__)
        error = "向量服务或模型不可用"
    with rt.db.begin() as db:
        db.execute(text("SELECT id FROM case_file WHERE id=:cid FOR NO KEY UPDATE"), p)
        if not db.scalar(
            text("SELECT id FROM retrieval_job WHERE id=:id AND revision=:revision FOR UPDATE"), p
        ):
            return True
        if not permitted(db, p) or wanted != snapshot(db, p):
            finish(db, p, "skipped", "范围已变化")
            return True
        if obsolete and not error:
            db.execute(
                text(
                    "DELETE FROM retrieval_window WHERE item_id=:item_id AND vector_key=ANY(:keys)"
                ),
                dict(p, keys=obsolete),
            )
        records = [
            dict(
                p,
                unit=unit,
                layer=layer,
                pos=offset,
                tokens=terms(value),
                key=k,
                model=models.get(k, saved.get(k)),
            )
            for k, (unit, layer, offset, value) in wanted.items()
            if k not in saved or k in models
        ]
        if records:
            db.execute(
                text("""INSERT INTO retrieval_window(firm_id,case_id,item_id,unit_id,layer,ordinal,terms,vector_key,model)
                VALUES(:firm,:cid,:item_id,:unit,:layer,:pos,:tokens,:key,:model)
                ON CONFLICT(vector_key) DO UPDATE SET model=EXCLUDED.model,layer=EXCLUDED.layer"""),
                records,
            )
        for layer in ("formal", "review"):
            keys = [k for k, v in wanted.items() if v[1] == layer]
            if keys:
                db.execute(
                    text(
                        "UPDATE retrieval_window SET layer=:layer WHERE item_id=:item_id AND vector_key=ANY(:keys) AND layer<>:layer"
                    ),
                    dict(p, keys=keys, layer=layer),
                )
        if error:
            finish(db, p, "failed", error)
        elif wanted:
            finish(db, p, "ready")
        else:
            finish(db, p, "skipped", "无合格可定位原文")
    return True


async def loop(rt):
    while True:
        try:
            if await asyncio.to_thread(process_one, rt):
                continue
        except Exception as exc:  # noqa: BLE001 租约过期后可继续
            logging.getLogger("caseaxis").error("索引待恢复 %s", type(exc).__name__)
        await asyncio.sleep(3)
