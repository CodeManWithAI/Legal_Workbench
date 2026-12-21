"""一次核定单件普通原文并将所选核定版本纳入同一个材料版本。"""

from . import parse_routes
from .operations import conflict, fields, string
from .organization import check
from .protocol import Problem


def batch_review(op, key, body):
    fields(body, ["file_version_id", "source_revision", "run_id", "selected", "reason"])
    from .parse_formats import ready

    if not ready(op):
        raise Problem(404)
    op.allowed([key], "verify_material")
    doc = op.docs[key]
    op.match(doc["revision"])
    reason = string(body["reason"], 500)
    selected = body["selected"]
    check(isinstance(selected, list) and 0 < len(selected) <= 5000)
    wanted = {}
    for sel in selected:
        check(isinstance(sel, dict))
        fields(sel, ["id", "revision"])
        check(
            isinstance(sel["id"], str) and sel["id"] not in wanted and type(sel["revision"]) is int
        )
        wanted[sel["id"]] = sel["revision"]
    locked = op.query(
        "SELECT revision FROM intake_item WHERE id=:target AND case_id=:cid AND firm_id=:firm FOR UPDATE"
    ).scalar_one()
    run = parse_routes.current(op, body["run_id"], lock=True)
    op.sources = {
        key: op.query(
            "SELECT max(item_revision) FROM item_review WHERE item_id=:target AND case_id=:cid AND firm_id=:firm"
        ).scalar()
    }
    if (
        locked != doc["revision"]
        or run.superseded
        or str(run.item_id) != key
        or doc["file_version_id"] != body["file_version_id"]
        or str(run.file_version_id) != body["file_version_id"]
        or op.sources[key] != run.source_revision
        or body["source_revision"] != run.source_revision
    ):
        raise Problem(412)
    if run.state not in ("SUCCEEDED", "PARTIAL_SUCCESS"):
        conflict()
    op.query("SELECT id FROM parse_review WHERE run_id=:r ORDER BY id FOR UPDATE", r=run.id).all()
    result = parse_routes.read_segments(op, run)
    parts = {p["id"]: p for g in result["passages"] for p in g["parts"]}
    units = [u for u in result["units"] if u["id"] in wanted]
    if len(units) != len(wanted) or any(wanted[u["id"]] != u["review"]["revision"] for u in units):
        raise Problem(412)
    if any(not parts[u["id"]]["eligible"] for u in units):
        conflict()
    prior = next(
        (
            v
            for v in op.rows.values()
            if v["kind"] == "material" and v["current"] and v["items"] == [key]
        ),
        None,
    )
    kept = (
        [i for i in prior["units"] if op.rows[i]["current"] and not op.rows[i]["impact"]]
        if prior
        else []
    )
    included = set(kept)
    mapped = {}
    decisions = []
    for u in units:
        uid = parts[u["id"]].get("accepted_id")
        if uid:
            old = op.find(uid, "unit", fresh=True)
            check(old["items"] == [key] and old["source"] != "AUTO" and old["quality"] == "清晰")
        else:
            rev = op.query(
                "SELECT * FROM parse_review WHERE id=:review AND run_id=:r",
                review=u["review"]["id"],
                r=run.id,
            ).one()
            uid = parse_routes.accept(op, rev, key, "")
            op.insert(
                "parse_history",
                review_id=rev.id,
                author_id=op.viewer,
                action="ACCEPT",
                body="",
                reason=reason,
                revision=rev.revision,
                unit_id=uid,
            )
            op.query(
                "UPDATE parse_review SET revision=revision+1,state='ACCEPT',claimed_by=NULL,claimed_at=NULL WHERE id=:review",
                review=rev.id,
            )
        mapped[u["id"]] = uid
        if uid not in included:
            kept.append(uid)
            included.add(uid)
            decisions.append(
                op.save(
                    "review",
                    "纳入",
                    {
                        "topic": "校对",
                        "unit_id": uid,
                        "reason": reason,
                        "field": "原文",
                        "value": "",
                        "batch": str(op.event),
                    },
                    [key],
                    [uid],
                    kind_label="校对",
                )["id"]
            )
    if not decisions:
        conflict()
    chain = prior["chain"] if prior else op.insert("material", item_id=key)
    material = op.save("material", "已纳入", {"units": kept}, [key], prior=prior, chain=chain)
    for n, uid in enumerate(kept, 1):
        op.insert(
            "material_part", material_version_id=material["id"], position=n, unit_version_id=uid
        )
    revision = op.query(
        "UPDATE intake_item SET revision=revision+1 WHERE id=:target RETURNING revision"
    ).scalar_one()
    op.meta.update(
        item_id=key,
        run_id=str(run.id),
        source_revision=run.source_revision,
        selected=len(mapped),
        unselected=len(parts) - len(mapped),
        included=len(decisions),
        method="batch_review",
    )
    return dict(material, item_revision=revision, versions=mapped, decisions=decisions)
