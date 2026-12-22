"""案件内检索。将昂贵的推理移出事务，展示及封包前再次校验。"""

from collections import Counter

from psycopg.types.json import Jsonb

from .access import as_id, manage
from .intake_access import Transfer
from .operations import digest
from .organization import check
from .protocol import Problem
from .retrieval_rank import criteria, rank, terms
from .retrieval_scope import documents, scope


def build_index(op, key, b):
    manage(op.case)
    check(not b)
    docs = documents(op)
    checked = [d for d in docs if op.docs[str(d)]["source_check"] == "CHECKED"]
    op.allowed([str(d) for d in checked])
    count = op.query(
        """INSERT INTO retrieval_job(firm_id,case_id,item_id,requested_by)
        SELECT :firm,:cid,unnest(CAST(:docs AS uuid[])),:viewer
        ON CONFLICT(item_id) DO UPDATE SET state='pending',reason=NULL,
        requested_by=:viewer,revision=retrieval_job.revision+1,updated_at=clock_timestamp()
        WHERE retrieval_job.state NOT IN ('pending','working')""",
        docs=checked,
    ).rowcount
    return {"queued": count}


def indexed(op, rows, review, q=""):
    # GIN 先选命中窗口。未命中窗口仅返回长度，保留授权语料的 BM25 分母。
    return {
        r.vector_key: (str(r.unit_id), r.terms if r.terms is not None else r.size, r.model)
        for r in op.query(
            """
      SELECT w.vector_key,w.unit_id,t.terms,cardinality(w.terms) AS size,w.model
      FROM retrieval_window w LEFT JOIN retrieval_window t
        ON t.id=w.id AND t.terms && CAST(:tokens AS text[])
      WHERE w.case_id=:cid AND w.firm_id=:firm AND w.layer=:layer
        AND w.unit_id=ANY(CAST(:units AS uuid[]))""",
            tokens=terms(q),
            layer="review" if review else "formal",
            units=[r.id for r in rows.values()],
        )
    }


def stamp(op, rows, index, review):
    return digest(
        [
            str(op.viewer),
            sorted(str(d) for d in documents(op, review)),
            sorted(rows),
            sorted((k, v[2]) for k, v in index.items()),
        ]
    )


def retrieval_status(op, key, b):
    review = op.ctx.request.query_params.get("layer") == "review"
    docs = documents(op, review)
    rows = scope(op, review)
    index = indexed(op, rows, review)
    jobs = {
        j.item_id: j
        for j in op.query(
            """SELECT item_id,state FROM retrieval_job WHERE case_id=:cid
        AND firm_id=:firm AND item_id=ANY(CAST(:docs AS uuid[]))""",
            docs=docs,
        )
    }
    by_item = Counter(r.item for r in rows.values())
    incomplete = {uid for uid, _, model in index.values() if not model}
    ready = {uid for uid, _, model in index.values() if model} - incomplete
    counts = Counter()
    complete = Counter(rows[uid].item for uid in ready)
    for doc in docs:
        if op.docs[str(doc)]["source_check"] != "CHECKED":
            state = "来源待核"
        elif not by_item[doc]:
            state = "无本层合格原文"
        elif complete[doc] == by_item[doc]:
            state = "已完成"
        elif doc not in jobs:
            state = "未构建"
        else:
            state = {
                "pending": "待处理",
                "working": "处理中",
                "failed": "失败",
                "skipped": "跳过",
            }.get(jobs[doc].state, "待补建")
        counts[state] += 1
    return {
        "counts": counts,
        "eligible": len(rows),
        "ready": len(ready),
        "version": stamp(op, rows, index, review),
        "can_build": op.manager
        and op.case.status == "办理中"
        and any(op.docs[str(d)]["source_check"] == "CHECKED" for d in docs),
    }


def describe(op, row, history=False):
    doc = op.docs[str(row.item)]
    data = row.payload
    entry = any(
        v["kind"] == "entry"
        and v["current"]
        and not v["impact"]
        and str(row.id) in v["deps"]
        and v["state"] != "已撤回"
        for v in op.rows.values()
    )
    return dict(
        id=str(row.id),
        item_id=str(row.item),
        file_version_id=str(row.file_version_id),
        name=doc["original_name"],
        revision=row.revision,
        history=history,
        entry=entry,
        source=data.get("source"),
        severity=row.severity,
        **{k: data[k] for k in ("quote", "page", "box", "location") if k in data},
    )


def run(op, b, review, analysis):
    q, accept = criteria(b)
    rows = scope(op, review)
    index = indexed(op, rows, review, q if analysis is None else "")
    ready = {uid for uid, _, _ in index.values()}
    signature = stamp(op, rows, index, review)
    if analysis is None:
        quotes = {
            k: r.payload["quote"]
            for k, r in rows.items()
            if k in ready and accept(r.payload["quote"])
        }
        allowed = {k: v for k, v in index.items() if v[0] in quotes}
        name = op.ctx.rt.db.url.database
        return Transfer(lambda: (signature, rank(q, quotes, allowed, name)))
    if isinstance(analysis, Problem):
        raise analysis
    prior, result = analysis
    if prior != signature:
        raise Problem(409, "STATE_CONFLICT")
    if not any(s in ("有命中", "无命中") for s in result["paths"].values()):
        raise Problem(503)
    result.update(eligible=len(rows), unindexed=len(rows) - len(ready), version=signature)
    if not ready:
        result["paths"] = dict.fromkeys(result["paths"], "未检索")
    op.meta.update(elapsed_ms=result["elapsed_ms"], layer="review" if review else "formal")
    if not review:
        for hit in result["rows"]:
            r = rows[hit["id"]]
            hit.update(
                item_id=str(r.item), file_version_id=str(r.file_version_id), revision=r.revision
            )
        pack = op.query(
            """INSERT INTO retrieval_pack(firm_id,case_id,owner_id,manifest)
            VALUES(:firm,:cid,:viewer,:manifest) RETURNING id""",
            manifest=Jsonb(dict(result, scope_ids=sorted({str(r.item) for r in rows.values()}))),
        ).scalar_one()
        result["pack"] = str(pack)
        op.meta["pack"] = str(pack)
    return dict(result, rows=[hit | describe(op, rows[hit["id"]]) for hit in result["rows"]])


def retrieve(op, key, b, analysis=None):
    return run(op, b, False, analysis)


def review_leads(op, key, b, analysis=None):
    return run(op, b, True, analysis)


def replay_pack(op, pack):
    documents(op)
    manifest = op.query(
        """SELECT manifest FROM retrieval_pack WHERE id=:pid AND owner_id=:viewer
        AND firm_id=:firm AND case_id=:cid""",
        pid=as_id(pack),
    ).scalar_one_or_none()
    if manifest is None:
        raise Problem(404)
    if not all(
        i in op.docs and op.docs[i]["source_check"] == "CHECKED" for i in manifest.pop("scope_ids")
    ):
        raise Problem(404)
    current = scope(op, False)
    hits = manifest["rows"]
    historical = {
        str(r.id): r
        for r in op.query(
            """SELECT id,items[1] AS item,payload,revision,NULL AS severity,
        payload->>'file_version_id' AS file_version_id FROM content_unit_version WHERE case_id=:cid
        AND firm_id=:firm AND id=ANY(CAST(:ids AS uuid[])) AND items[1]=ANY(CAST(:docs AS uuid[]))""",
            ids=[as_id(h["id"]) for h in hits if h["id"] not in current],
            docs=documents(op),
        )
    }
    result = []
    for hit in hits:
        uid = hit["id"]
        r = current.get(uid) or historical.get(uid)
        doc = op.docs.get(hit["item_id"])
        if (
            not r
            or not doc
            or doc["source_check"] != "CHECKED"
            or doc["file_version_id"] != hit["file_version_id"]
            or str(r.item) != hit["item_id"]
        ):
            raise Problem(404)
        result.append(hit | describe(op, r, uid not in current))
    op.meta["pack"] = str(pack)
    return dict(manifest, rows=result, pack=str(pack))


def retrieval_pack(op, key, b):
    return replay_pack(op, key)


def retrieval_source(op, key, b):
    pack = op.ctx.request.query_params.get("pack")
    if pack:
        for hit in replay_pack(op, pack)["rows"]:
            if hit["id"] == key:
                return hit
        raise Problem(404)
    return locate(op, key, False)


def review_source(op, key, b):
    return locate(op, key, True)


def locate(op, key, review):
    row = scope(op, review).get(key)
    if not row:
        raise Problem(404)
    return describe(op, row)
