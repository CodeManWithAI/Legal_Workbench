"""原件、人工标注、材料审核和逻辑证据。"""

import json
from uuid import uuid4

from cryptography.fernet import InvalidToken

from .access import as_id, manage
from .annotations import fixtures
from .operations import conflict, digest, fields, string
from .organization import check, enum, ids, impact
from .organization_search import FILTERS, search_page
from .protocol import Problem


def browse(op, key, b):
    fields(b, [], ["view", "query", "filters", "cursor", "limit"])
    view = enum(b.get("view", "items"), ["items", "entries", "issues", "workspace"])
    filters = b.get("filters", {})
    q = b.get("query", "")
    limit = b.get("limit", 20)
    check(
        isinstance(q, str)
        and len(q) <= 200
        and "\x00" not in q
        and isinstance(filters, dict)
        and type(limit) is int
        and 1 <= limit <= 100
    )
    check(all(isinstance(x, str) and len(x) <= 120 and "\x00" not in x for x in filters.values()))
    fields(filters, [], list(FILTERS))
    signature = digest(
        [
            str(op.cid),
            str(op.viewer),
            view,
            q,
            filters,
            limit,
            [(i, op.rights[i], r["revision"]) for i, r in op.docs.items()],
            [(k, r["impact"]) for k, r in op.rows.items()],
        ]
    )
    if view == "workspace":
        from .case_conflicts import eligible
        from .ledger import confirmation_checks

        return {
            "conflict_facts": list(eligible(op)) if "resolve_conflict" in op.actions else [],
            "fact_checks": confirmation_checks(op) if op.manager else {},
            "items": list(op.docs.values()),
            "records": list(op.rows.values()),
            "total": len(op.docs),
            "next_cursor": None,
            "version": signature,
            "manager": op.manager,
            "actions": op.actions,
        }
    start = 0
    if b.get("cursor"):
        try:
            sig, start = json.loads(op.ctx.rt.cipher.decrypt(b["cursor"].encode(), ttl=1800))
            check(sig == signature)
        except (InvalidToken, ValueError, AttributeError, TypeError):
            raise Problem(400) from None
    rows, total = search_page(op, view, q, filters, limit, start)
    next_pos = start + limit
    return {
        "total": total,
        "items": rows,
        "next_cursor": op.ctx.rt.cipher.encrypt(json.dumps([signature, next_pos]).encode()).decode()
        if next_pos < total
        else None,
    }


def item(op, key, b):
    op.allowed([key], ready=False)
    return dict(
        **op.docs[key],
        samples=fixtures(op.docs[key]["sha256"])
        if "edit_split" in op.rights[key] and op.docs[key]["source_check"] == "CHECKED"
        else [],
        records=[r for r in op.rows.values() if key in r["items"]],
    )


def read_back(op, key, kind):
    r = op.find(key, kind)
    return {
        "record": r,
        "history": [v for v in op.rows.values() if v["chain"] == r["chain"]],
        "references": [v for v in op.rows.values() if key in v["deps"]],
    }


def unit(op, key, b):
    return read_back(op, key, "unit")


def material_unit(op, key, u, previous=None):

    from psycopg.types.json import Jsonb

    i = op.raw[key]
    if previous and previous.get("location"):
        anchor = op.query(
            "SELECT anchor_id FROM content_unit_version WHERE id=:v", v=previous["id"]
        ).scalar_one()
        u.update(location=previous["location"], run_id=previous.get("run_id"))
        result = op.save("unit", "人工校正", u, [key], prior=previous, anchor_id=anchor)
        if "".join(previous["quote"].split()) != "".join(u["quote"].split()) or u.get(
            "quality"
        ) != previous.get("quality"):
            impact(op, [previous["id"]], result["id"], "原文已校正")
        return result
    anchor = op.insert(
        "source_anchor",
        item_id=i.id,
        file_version_id=i.file_version_id,
        page_no=u["page"],
        region=Jsonb(u["box"]),
        rotation=u["rotation"],
    )
    chain = previous["chain"] if previous else op.insert("content_unit", item_id=i.id)
    result = op.save("unit", "人工标注", u, [key], prior=previous, chain=chain, anchor_id=anchor)
    if previous:
        impact(op, [previous["id"]], result["id"], "原文已校正")
    return result


def edit_item(op, key, b):
    op.allowed([key])
    op.match(op.docs[key]["revision"])
    if b["file_version_id"] != op.docs[key]["file_version_id"]:
        raise Problem(412)
    op.query("UPDATE intake_item SET revision=revision+1 WHERE id=:target")


def annotate(op, key, b):
    import io
    import math

    from PIL import Image
    from pypdf import PdfReader

    from .vault import Vault
    from .vault import digest as checksum

    op.allowed([key], "edit_split")
    fields(
        b,
        ["file_version_id", "page", "box", "quote", "quality"],
        ["source", "context", "order", "overlap", "gap"],
    )
    check(op.raw[key].detected_type in ("pdf", "png", "jpg", "jpeg"))
    edit_item(op, key, b)
    p = b["page"]
    rect = b["box"]
    check(type(p) is int and p > 0 and isinstance(rect, list) and len(rect) == 4)
    check(all(type(x) in (int, float) and 0 <= x <= 1 and math.isfinite(x) for x in rect))
    x, y, w, h = rect
    check(w > 0 and h > 0 and x + w <= 1.000000001 and y + h <= 1.000000001)
    quote = string(b["quote"], 8000)
    source = enum(b.get("source", "MANUAL"), ["MANUAL", "FIXTURE"])
    quality = enum(b["quality"], ["清晰", "待核", "低清", "缺页", "断档"])
    i = op.raw[key]
    if source == "FIXTURE":
        check({"page": p, "box": rect, "quote": quote, "quality": quality} in fixtures(i.sha256))
    raw = Vault(op.ctx.rt).read(i.object_key, i.object_version, i.size_bytes)
    if checksum(raw) != i.sha256:
        raise Problem(503)
    if raw.startswith(b"%PDF"):
        pages = PdfReader(io.BytesIO(raw)).pages
        check(p <= len(pages))
        rotation = pages[p - 1].rotation
    else:
        check(p == 1)
        with Image.open(io.BytesIO(raw)) as im:
            rotation = {3: 180, 6: 90, 8: 270}.get(im.getexif().get(274), 0)
    check(type(b.get("overlap", False)) is bool)
    order = b.get("order", 0)
    check(type(order) is int and 0 <= order <= 99999)
    values = dict(b, quote=quote, source=source, rotation=rotation)
    for k in ["context", "gap"]:
        if b.get(k):
            values[k] = string(b[k], 500)
    return material_unit(op, key, values)


def review(op, key, b):
    fields(b, ["file_version_id", "unit_id", "decision", "reason"], ["value", "field"])
    op.allowed([key], "edit_split" if b["decision"] == "建议" else "verify_material")
    edit_item(op, key, b)
    u = op.find(b["unit_id"], "unit", fresh=True)
    check(u["items"] == [key])
    d = enum(b["decision"], ["建议", "暂缓", "待补", "退回", "采纳", "纳入"])
    reason = string(b["reason"], 500)
    field = enum(b.get("field", "原文"), ["原文", "金额", "案由", "身份", "归属", "质量"])
    value = string(b["value"], 8000) if b.get("value") else ""
    if d in ("建议", "采纳"):
        check(value)
    payload = {
        "topic": "校对",
        "unit_id": u["id"],
        "reason": reason,
        "field": field,
        "value": value,
    }
    decision = op.save("review", d, payload, [key], [u["id"]], kind_label="校对")
    if d == "采纳" and field in ("原文", "质量"):
        check(u.get("source") != "AUTO")
        new = {
            k: u[k]
            for k in (
                "page",
                "box",
                "quote",
                "rotation",
                "quality",
                "file_version_id",
                "order",
                "context",
                "overlap",
                "gap",
            )
            if k in u
        }
        new.update(source="MANUAL", quote=value if field == "原文" else u["quote"], quality="清晰")
        decision["unit"] = material_unit(op, key, new, u)["id"]
    if d not in ("纳入", "退回", "待补"):
        return decision
    if d == "纳入":
        check(u["quality"] == "清晰" and u.get("source") != "AUTO")
    prior = next(
        (
            r
            for r in op.rows.values()
            if r["kind"] == "material" and r["current"] and r["items"] == [key]
        ),
        None,
    )
    accepted = (
        [
            v
            for v in prior["units"]
            if v != u["id"] and op.rows[v]["current"] and not op.rows[v]["impact"]
        ]
        if prior
        else []
    )
    if d == "纳入":
        accepted.append(u["id"])
    elif prior and u["id"] in prior["units"]:
        affected = [
            r["id"] for r in op.rows.values() if r["kind"] == "entry" and u["id"] in r["deps"]
        ]
        impact(op, affected, decision["id"], "材料重新审核")
    chain = prior["chain"] if prior else op.insert("material", item_id=key)
    m = op.save(
        "material",
        "已纳入" if accepted else d,
        {"units": accepted},
        [key],
        prior=prior,
        chain=chain,
    )
    for pos, uid in enumerate(accepted, 1):
        op.insert("material_part", material_version_id=m["id"], position=pos, unit_version_id=uid)
    return decision


def structure(op, groups, act, formal=False):
    check(isinstance(groups, list) and len(groups) > 0)
    chosen = []
    result = []
    for g in groups:
        check(isinstance(g, dict))
        fields(g, ["title", "units"], ["category", "tags", "summary", "purpose"])
        units = ids(g["units"])
        normalized = {"title": string(g["title"]), "units": units}
        for k in ["category", "tags"]:
            normalized[k] = string(g[k]) if g.get(k) else ""
        for k in ("summary", "purpose"):
            if k in g:
                normalized[k] = "" if g[k] == "" else string(g[k], 500)
        for uid in units:
            u = op.find(uid, "unit", fresh=True)
            op.allowed(u["items"], act)
            if formal and u["quality"] != "清晰":
                conflict()
            chosen.append(u)
        result.append(normalized)
    return result, chosen


def draft(op, key, b):
    return draft_update(op, None, b)


def draft_row(op, key):
    r = op.find(key, "review")
    check(r["topic"] == "拆分")
    return r


def revise(op, key, b):
    prior = draft_row(op, key)
    op.match(prior["revision"])
    if not prior["current"] or prior["state"] == "已确认":
        raise Problem(412)
    op.allowed(prior["items"], "edit_split")
    return draft_update(op, prior, b)


def draft_update(op, prior, b):
    fields(b, ["groups", "submit"], ["reason"])
    check(type(b["submit"]) is bool)
    groups, units = structure(op, b["groups"], "edit_split")
    args = {
        "topic": "拆分",
        "groups": groups,
        "reason": string(b["reason"], 500) if b.get("reason") else "",
    }
    return op.save(
        "review",
        "待确认" if b["submit"] else "草稿",
        args,
        [r["items"][0] for r in units],
        [r["id"] for r in units],
        prior=prior,
        kind_label="拆分",
    )


def draft_info(op, key, b):
    draft_row(op, key)
    return read_back(op, key, "review")


def part(op, u):
    row = op.query(
        """SELECT p.id FROM material_part p JOIN material_version m ON m.id=p.material_version_id
        WHERE p.case_id=:cid AND p.firm_id=:firm AND p.unit_version_id=:u
        AND NOT EXISTS(SELECT 1 FROM material_version n WHERE n.chain_id=m.chain_id AND n.revision>m.revision)
        AND NOT EXISTS(SELECT 1 FROM org_impact j WHERE j.case_id=:cid AND j.target_id=m.id)""",
        u=u["id"],
    ).scalar()
    if not row:
        conflict()
    return row


def confirm_draft(op, key, b):
    """主办一次提交并确认，两个版本与全部条目共用事务和幂等回执。"""
    manage(op.case)
    fields(b, ["groups"], ["draft_id", "reason"])
    prior = None
    if "draft_id" in b:
        prior = draft_row(op, b["draft_id"])
        op.match(prior["revision"])
        if not prior["current"] or prior["impact"] or prior["state"] in ("已确认", "待确认"):
            raise Problem(412)
        op.allowed(prior["items"], "edit_split")
        op.allowed(prior["items"], "confirm_split")
    reason = b.get("reason", "")
    check(isinstance(reason, str))
    reason = reason.strip() or "主办律师直接确认生成证据条目"
    submitted = draft_update(op, prior, {"groups": b["groups"], "submit": True, "reason": reason})
    op.meta["submitted"] = submitted["id"]
    # 重新读取刚提交的版本及其实际链 ID，保留变更前材料的权限范围。
    used = op.used.copy()
    op.load()
    op.allowed(sorted(used), "confirm_split")
    old = draft_row(op, submitted["id"])
    return finalize(op, old, b["groups"], "已确认", reason)


def decide(op, key, b):
    fields(b, ["decision", "reason"], ["groups"])
    old = draft_row(op, key)
    op.allowed(old["items"], "confirm_split")
    op.match(old["revision"])
    if not old["current"] or old["impact"]:
        raise Problem(412)
    if old["state"] != "待确认":
        conflict()
    d = enum(b["decision"], ["暂不拆分", "退回", "已确认"])
    return finalize(op, old, b.get("groups", old["groups"]), d, b["reason"])


def finalize(op, old, proposed, d, reason):
    groups, units = structure(op, proposed, "confirm_split", d == "已确认")
    result = op.save(
        "review",
        d,
        {"topic": "拆分", "groups": groups, "reason": string(reason, 500)},
        old["items"] + [r["items"][0] for r in units],
        [r["id"] for r in units],
        prior=old,
        kind_label="拆分",
    )
    if d != "已确认":
        return result
    result["entries"] = []
    for pos, g in enumerate(groups, 1):
        chain = op.insert("evidence", draft_id=result["id"], position=pos)
        parts = []
        for uid in g["units"]:
            u = op.find(uid, "unit", fresh=True)
            parts.append(
                dict(
                    id=str(uuid4()),
                    unit_id=uid,
                    item_id=u["items"][0],
                    **{
                        k: u.get(k)
                        for k in (
                            "quote",
                            "page",
                            "box",
                            "context",
                            "order",
                            "gap",
                            "overlap",
                            "quality",
                            "source",
                            "file_version_id",
                            "location",
                            "run_id",
                        )
                    },
                )
            )
        item = op.save(
            "entry",
            "已确认",
            dict(**g, parts=parts, draft_id=result["id"]),
            [p["item_id"] for p in parts],
            g["units"],
            chain=chain,
        )
        for order, p in enumerate(parts, 1):
            op.insert(
                "evidence_ref",
                id=p["id"],
                entry_id=item["id"],
                part_id=part(op, op.rows[p["unit_id"]]),
                position=order,
            )
        result["entries"].append(item["id"])
    return result


def entry(op, key, b):
    return read_back(op, key, "entry")


def withdraw(op, key, b):
    fields(b, ["reason"])
    old = op.find(key, "entry")
    op.allowed(old["items"], "confirm_split")
    op.match(old["revision"])
    if not old["current"] or old["state"] == "已撤销":
        raise Problem(412)
    result = op.save(
        "entry",
        "已撤销",
        {"title": old["title"], "reason": string(b["reason"], 500), "parts": []},
        old["items"],
        prior=old,
    )
    impact(op, [key], result["id"], "逻辑条目已撤销")
    return result


def reference(op, key, fresh=True):
    r = op.query(
        """SELECT ref.entry_id,part.unit_version_id,a.item_id,a.file_version_id
        FROM evidence_ref ref JOIN material_part part ON ref.part_id=part.id
        JOIN content_unit_version u ON part.unit_version_id=u.id JOIN source_anchor a ON a.id=u.anchor_id
        JOIN intake_item i ON i.id=a.item_id AND i.file_version_id=a.file_version_id
        WHERE ref.case_id=:cid AND ref.firm_id=:firm AND ref.id=:ref""",
        ref=as_id(key),
    ).one_or_none()
    if not r:
        raise Problem(404)
    rec = op.find(r.entry_id, "entry", fresh=fresh)
    ref = next((p for p in rec["parts"] if p["id"] == key), None)
    if not ref or (ref["item_id"], ref["unit_id"], ref["file_version_id"]) != (
        str(r.item_id),
        str(r.unit_version_id),
        str(r.file_version_id),
    ):
        conflict()
    return rec, ref


def locate(op, key, b):
    rec, p = reference(op, key, False)
    op.allowed(rec["items"], ready=False)
    op.meta.update(
        entry_version=rec["id"],
        revision=rec["revision"],
        file_version=p["file_version_id"],
        unit_version=p["unit_id"],
        grants=[str(op.grants["read_original"].id)] if "read_original" in op.grants else [],
    )
    return {
        "part": p,
        "original": op.docs[p["item_id"]],
        "history": not rec["current"] or bool(rec["impact"]),
        "associations": [
            r for r in op.rows.values() if r.get("ref") == key or rec["id"] in r["deps"]
        ],
    }
