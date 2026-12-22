"""逐版登记律师核对过的公开法源定位。只处理元数据，不访问外站。"""

import re
from datetime import date
from urllib.parse import urlsplit
from uuid import uuid4

from psycopg.types.json import Jsonb

from .access import as_id
from .operations import conflict, fields, invalid, string
from .protocol import Problem

OFFICIAL = {
    "www.gov.cn",
    "gov.cn",
    "npc.gov.cn",
    "www.npc.gov.cn",
    "flk.npc.gov.cn",
    "www.court.gov.cn",
    "court.gov.cn",
    "wenshu.court.gov.cn",
    "rmfyalk.court.gov.cn",
    "gongbao.court.gov.cn",
    "spp.gov.cn",
    "www.spp.gov.cn",
    "www.moj.gov.cn",
}
LIMITS = {
    "title": 160,
    "region": 64,
    "authority": 120,
    "number": 120,
    "locator": 120,
    "version": 80,
    "conditions": 240,
    "similarity": 240,
    "difference": 240,
}
DATES = ("as_of", "published", "effective", "expires")
LABELS = {
    "authority": "发布机关或法院",
    "number": "文号或案号",
    "locator": "条款或段落定位",
    "version": "对应版本",
    "url": "官方原文地址",
    "published": "公布或裁判日期",
    "effective": "生效日期",
    "conditions": "适用条件",
    "similarity": "相似点",
    "difference": "关键差异",
}


def _source(value):
    if (
        not isinstance(value, str)
        or len(value) > 1024
        or not re.fullmatch(r"https://[A-Za-z0-9_./?=&\-#]+", value)
    ):
        invalid()
    link = urlsplit(value)
    if link.netloc not in OFFICIAL or not link.path.strip("/") or "//" in link.path:
        invalid()
    if any(segment in (".", "..") for segment in link.path.split("/")):
        invalid()
    if link.query and not all(
        re.fullmatch(r"(id|docId|gid|index|articleId)=[a-zA-Z0-9_-]{1,128}", pair)
        for pair in link.query.split("&")
    ):
        invalid()
    if link.fragment and not re.fullmatch(r"[\w.-]{1,128}", link.fragment):
        invalid()
    return value


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        invalid()
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        invalid()


def validate(b):
    """不接受客户端指定的来源授权、核验人、核验时间或批准状态。"""
    fields(
        b,
        ("kind", "title", "region", "as_of", "retain"),
        (*LIMITS, *DATES, "url", "verified", "conflict", "previous_id"),
    )
    if b["kind"] not in ("law", "case") or b["retain"] is not True:
        invalid()
    if any(type(b.get(key, False)) is not bool for key in ("verified", "conflict")):
        invalid()
    value = {"kind": b["kind"], "conflict": b.get("conflict", False)}
    for key, limit in LIMITS.items():
        v = b.get(key, "")
        if key not in ("title", "region") and v == "":
            value[key] = ""
            continue
        if not string(v, limit).isprintable() or "://" in v:
            invalid()
        value[key] = v.strip()
    for key in DATES:
        v = b.get(key, "")
        value[key] = _date(v) if key == "as_of" or v != "" else ""
    value["url"] = _source(b["url"]) if b.get("url", "") != "" else ""
    if value["effective"] and value["expires"] and value["effective"] >= value["expires"]:
        invalid()
    other = (
        ("conditions", "effective", "expires")
        if b["kind"] == "case"
        else ("similarity", "difference")
    )
    if any(value[key] for key in other):
        invalid()
    return value


def issues(item):
    """失效日不包含在适用期间。字段缺失不能靠最新版本补齐。"""
    law = item["kind"] == "law"
    required = ["authority", "number", "locator", "version", "url", "published"]
    required += ["effective", "conditions"] if law else ["similarity", "difference"]
    result = ["缺少" + LABELS[key] for key in required if not item[key]]
    if item["conflict"]:
        result.append("来源或版本存在冲突")
    if item["published"] > item["as_of"]:
        result.append("公布或裁判日晚于所选时点")
    if law:
        if item["effective"] > item["as_of"] or (
            item["expires"] and item["expires"] <= item["as_of"]
        ):
            result.append("所选时点缺少对应有效版本")
        if item["effective"] and item["published"] > item["effective"]:
            result.append("公布与生效先后关系待复核")
    return result


def _identity(item):
    """比对同一地域、同一时点下同条款或同裁判段的在用引用。"""
    subject = item["title"] if item["kind"] == "law" else item["number"]
    return item["kind"], item["region"], item["as_of"], subject, item["locator"]


def _edition(item):
    return tuple(
        item[k] for k in ("authority", "number", "version", "published", "effective", "expires")
    )


def _history(op):
    return (
        op.query("""
        SELECT l.*, a.display_name AS reviewer,
          max(l.revision) OVER (PARTITION BY l.chain_id) = l.revision AS latest
        FROM legal_citation l
        JOIN case_member m ON m.id=l.owner_id AND m.firm_id=l.firm_id AND m.case_id=l.case_id
        JOIN firm_member f ON f.id=m.membership_id AND f.firm_id=m.firm_id
        JOIN account a ON a.id=f.account_id
        WHERE l.firm_id=:firm AND l.case_id=:cid AND l.owner_id=:viewer
          AND l.request_id IS NULL
        ORDER BY l.created_at DESC,l.revision DESC,l.id
    """)
        .mappings()
        .all()
    )


def list_citations(op):
    rows = _history(op)
    versions = {}
    disputed = set()
    for row in rows:
        if row.latest:
            key = _identity(row.metadata)
            editions = versions.setdefault(key, set())
            editions.add(_edition(row.metadata))
            if len(editions) > 1 or row.metadata["conflict"]:
                disputed.add(key)
    results = []
    for row in rows:
        meta = row.metadata
        warnings = issues(meta)
        if row.latest and not meta["conflict"] and _identity(meta) in disputed:
            warnings.append("同一定位的在用引用版本冲突，请核对后更新")
        if not row.latest:
            warnings.append("已有更新版本，请复核引用")
        elif not row.verified_at and not warnings:
            warnings.append("请核对官方原文及对应版本后确认")
        approved = not warnings and row.state == "已核验" and bool(row.verified_at)
        results.append(
            {
                **meta,
                "id": str(row.id),
                "revision": row.revision,
                "chain_id": str(row.chain_id),
                "previous_id": str(row.previous_id) if row.previous_id else None,
                "current": row.latest,
                "state": "已核验" if approved else ("待核" if row.latest else "已替代"),
                "issues": warnings,
                "reviewer": row.reviewer if row.verified_at else "",
                "verified_at": row.verified_at.isoformat() if row.verified_at else None,
                "approved": approved,
            }
        )
    return results


def save(op, b):
    """调用方已核对主办身份并锁定案件，所有修订均追加快照。"""
    meta = validate(b)
    previous = as_id(b["previous_id"], 400) if b.get("previous_id") is not None else None
    rows = _history(op)
    chain, revision = uuid4(), 1
    verified = b.get("verified", False) and not issues(meta)
    if previous:
        prior = next((r for r in rows if r.id == previous), None)
        if not prior:
            raise Problem(404)
        if not prior.latest or prior.metadata["kind"] != meta["kind"]:
            conflict()
        chain, revision = prior.chain_id, prior.revision + 1
        # 修改后先存待核版本，避免沿用旧界面上勾选的声明。
        verified = verified and prior.metadata == meta
    if any(
        r.latest
        and r.chain_id != chain
        and _identity(r.metadata) == _identity(meta)
        and (r.metadata["conflict"] or _edition(r.metadata) != _edition(meta))
        for r in rows
    ):
        verified = False
    key = op.query(
        """
        INSERT INTO legal_citation(
            firm_id,case_id,owner_id,chain_id,revision,previous_id,metadata,state,verified_at
        ) VALUES(:firm,:cid,:viewer,:chain,:rev,:prior,:data,:state,
            CASE WHEN :verified THEN clock_timestamp() END) RETURNING id
        """,
        chain=chain,
        rev=revision,
        prior=previous,
        data=Jsonb(meta),
        state="已核验" if verified else "待核",
        verified=verified,
    ).scalar_one()
    op.meta.update(citation_id=str(key), revision=revision)
    return next(c for c in list_citations(op) if c["id"] == str(key))
