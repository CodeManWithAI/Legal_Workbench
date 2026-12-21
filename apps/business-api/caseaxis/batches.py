"""建批清单锁定，补交和独立重复交付均保留独立来源。"""

import re
from datetime import timedelta
from uuid import uuid4

from .access import as_id
from .intake_access import LIMITS, denied, quota
from .intake_tasks import people
from .operations import conflict, fields, invalid, string
from .protocol import Problem
from .team import date


def upload(op):
    if "upload" not in op.actions:
        denied(True)


def task(op, tid):
    if (
        tid
        and not op.query(
            """SELECT id FROM case_task WHERE case_id=:cid AND id=:t AND owner_id=:viewer
       AND kind='supplement' AND state='open' FOR UPDATE""",
            t=tid,
        ).scalar()
    ):
        conflict()


def prior_allowed(op, row):
    return (
        op.manager
        or (
            row.uploader_id == op.viewer
            and op.permits("upload", row.sensitivity, row.task_id, row.prior_item_id)
        )
        or any(
            op.permits(action, row.sensitivity, row.task_id, row.id)
            for action in ("upload", "organize", "read_original")
            if (action != "upload" or op.grants[action].scope_kind == "item")
        )
    )


def validate(op, i, receivers, tid, previous):
    from .parse_formats import FORMATS, LEGACY, ready

    if not isinstance(i, dict):
        invalid()
    fields(
        i,
        [
            "item_key",
            "original_name",
            "size_bytes",
            "sha256",
            "source_type",
            "delivery_channel",
            "copy_kind",
            "sensitivity",
            "received_at",
            "receiver_id",
        ],
        ["provider_name", "provider_org", "unknown_reason", "prior_item_id", "change_reason"],
    )
    v = {
        k: string(i[k], 255) if i.get(k) is not None else None
        for k in ["provider_name", "provider_org", "unknown_reason", "change_reason"]
    }
    for k in [
        "original_name",
        "source_type",
        "delivery_channel",
        "copy_kind",
        "sensitivity",
        "sha256",
    ]:
        v[k] = string(i[k], 255)
    v.update(
        item_key=as_id(i["item_key"], 400),
        receiver_id=as_id(i["receiver_id"], 400),
        received_at=date(i["received_at"]),
        size_bytes=i["size_bytes"],
        prior_item_id=as_id(i["prior_item_id"], 400) if i.get("prior_item_id") else None,
    )
    name = v["original_name"]
    if (
        v["receiver_id"] not in receivers
        or v["sensitivity"] not in ["L1", "L2", "L3"]
        or v["received_at"] > op.now
        or re.search(r"[/\\\x00-\x1f]", name)
        or "." not in name
        or name.rsplit(".", 1)[-1].lower() not in (FORMATS if ready(op) else LEGACY)
        or not re.fullmatch("[0-9a-f]{64}", v["sha256"])
        or type(v["size_bytes"]) is not int
        or v["size_bytes"] <= 0
        or bool(v["provider_name"] or v["provider_org"]) == bool(v["unknown_reason"])
        or bool(v["prior_item_id"]) != bool(v["change_reason"])
    ):
        invalid()
    quota(v["size_bytes"] <= LIMITS["max_file"])
    if not op.permits("upload", v["sensitivity"], tid, v["prior_item_id"]):
        denied(True)
    if v["prior_item_id"]:
        old = op.query(
            """SELECT i.*,b.uploader_id,b.task_id FROM intake_item i JOIN intake_submission b ON b.id=i.submission_id
            WHERE i.id=:id AND i.case_id=:cid AND b.state='submitted' AND i.blocked_at IS NULL""",
            id=v["prior_item_id"],
        ).one_or_none()
        if not old or (previous and old.submission_id != previous) or not prior_allowed(op, old):
            raise Problem(404)
    return v


def used(op):
    return op.query("""SELECT coalesce(sum(total_bytes),0) FROM intake_submission
        WHERE case_id=:cid AND (state='submitted' OR expires_at>:now)""").scalar_one()


def create_batch(op):
    body = op.body
    fields(body, ["items"], ["task_id", "prior_submission_id"])
    tid, previous = [
        as_id(body[k], 400) if body.get(k) else None for k in ("task_id", "prior_submission_id")
    ]
    task(op, tid)
    raw = body["items"]
    if not isinstance(raw, list) or not raw:
        invalid()
    quota(len(raw) <= LIMITS["max_items"])
    receivers = {p.receiver_id for p in people(op)}
    items = [validate(op, i, receivers, tid, previous) for i in raw]
    if len({i["item_key"] for i in items}) != len(raw) or (
        previous and not any(i["prior_item_id"] for i in items)
    ):
        invalid()
    size = sum(i["size_bytes"] for i in items)
    quota(size <= LIMITS["max_batch"] and used(op) + size <= LIMITS["max_case"])
    no = "S" + uuid4().hex[:14].upper()
    op.kind = "intake_submission"
    op.target = op.query(
        """INSERT INTO intake_submission(firm_id,case_id,submission_no,request_key,
       request_digest,uploader_id,uploader_role,grant_id,task_id,prior_submission_id,total_bytes,expires_at)
       VALUES(:firm,:cid,:no,:key,:hash,:viewer,:role,:g,:t,:prev,:size,:until) RETURNING id""",
        no=no,
        key=op.key,
        hash=op.hash,
        role=op.case.case_role,
        g=None if op.manager else op.grants["upload"].id,
        t=tid,
        prev=previous,
        size=size,
        until=op.now + timedelta(hours=LIMITS["retention_hours"]),
    ).scalar_one()
    result = []
    for i in items:
        cols = ",".join(i)
        params = ",".join(":" + k for k in i)
        iid = op.query(
            f"""INSERT INTO intake_item(firm_id,case_id,submission_id,created_at,{cols})
           VALUES(:firm,:cid,:target,clock_timestamp(),{params}) RETURNING id""",
            **i,
        ).scalar_one()
        result.append({"item_key": i["item_key"], "item_id": iid, "revision": 1})
        if i["unknown_reason"]:
            op.query(
                """INSERT INTO case_task(firm_id,case_id,owner_id,kind,title,related_id)
               SELECT :firm,:cid,id,'unknown','来源待查',:i FROM case_member WHERE case_id=:cid AND active AND is_lead""",
                i=iid,
            )
    op.meta.update(count=len(items), size=size)
    return {"id": op.target, "submission_no": no, "revision": 1, "items": result}


def submit(op):
    fields(op.body, [])
    op.match(op.batch.revision)
    if (
        op.batch.state != "uploading"
        or not op.items
        or any(i.state != "MERGED" or not i.stage_key for i in op.items)
    ):
        conflict()
    if sum(i.size_bytes for i in op.items) != op.batch.total_bytes:
        conflict()
    for i in op.items:
        old = op.query(
            """SELECT id FROM intake_item WHERE case_id=:cid AND sha256=:sha AND size_bytes=:size
            AND receipt_no IS NOT NULL AND blocked_at IS NULL ORDER BY created_at,id LIMIT 1""",
            sha=i.sha256,
            size=i.size_bytes,
        ).scalar()
        op.query(
            """UPDATE intake_item SET receipt_no=:no,duplicate_of_id=:old,
          state='SECURITY_CHECK',revision=revision+1 WHERE id=:id""",
            no="R" + uuid4().hex[:14].upper(),
            old=old,
            id=i.id,
        )
        op.query(
            """INSERT INTO outbox_event(firm_id,case_id,item_id,kind,object_key)
          VALUES(:firm,:cid,:i,'scan',:key)""",
            i=i.id,
            key=i.stage_key,
        )
    if op.batch.task_id:
        op.query(
            "UPDATE case_task SET state='review',revision=revision+1 WHERE id=:t",
            t=op.batch.task_id,
        )
    op.query("""UPDATE intake_submission SET state='submitted',submitted_at=:now,revision=revision+1
      WHERE id=:target""")
    op.meta.update(count=len(op.items), grant_id=str(op.grant) if op.grant else None)
    return {"batch_id": op.target, "submission_no": op.batch.submission_no, "state": "submitted"}


def own(op, b, i):
    return b.uploader_id == op.viewer and op.permits(
        "upload", i.sensitivity, b.task_id, i.prior_item_id
    )


def detail(op):
    b = op.batch
    rows = []
    for i in op.items:
        mine = own(op, b, i)
        original = op.permits("read_original", i.sensitivity, b.task_id, i.id)
        organize = op.permits("organize", i.sensitivity, b.task_id, i.id)
        if (
            not op.manager
            and not (mine and b.state in ("uploading", "submitted"))
            and not (b.state == "submitted" and (original or organize))
        ):
            continue
        row = {
            "id": i.id,
            "original_name": i.original_name,
            "size_bytes": i.size_bytes,
            "sensitivity": i.sensitivity,
            "receipt_no": i.receipt_no,
            "state": i.state,
            "failure_code": i.failure_code,
            "revision": i.revision,
            "read_original": original,
            "organize": organize,
            "report": mine or op.manager,
        }
        if mine or op.manager:
            row.update(sha256=i.sha256, item_key=i.item_key)
        if op.manager:
            row.update(
                {
                    k: getattr(i, k)
                    for k in (
                        "source_type",
                        "delivery_channel",
                        "copy_kind",
                        "provider_name",
                        "provider_org",
                        "unknown_reason",
                        "receiver_id",
                        "received_at",
                        "source_confirmed_at",
                        "prior_item_id",
                        "change_reason",
                        "source_check",
                        "duplicate_of_id",
                    )
                }
            )
            row["receiver_name"] = op.query(
                """SELECT a.display_name FROM account a JOIN firm_member f ON a.id=f.account_id
               WHERE f.id=:receiver""",
                receiver=i.receiver_id,
            ).scalar()
            row["reviews"] = [
                dict(r)
                for r in op.query(
                    """SELECT decision,reason,created_at,reviewer_id,file_version_id
               FROM item_review WHERE item_id=:i ORDER BY created_at DESC""",
                    i=i.id,
                ).mappings()
            ]
        if organize:
            row.update(category=i.category, notes=i.notes)
        if original:
            row.update(file_version_id=i.file_version_id, sha256=i.sha256)
        rows.append(row)
    if not rows:
        raise Problem(404)
    result = {
        "id": b.id,
        "submission_no": b.submission_no,
        "state": b.state,
        "created_at": b.created_at,
        "revision": b.revision,
        "submitted_at": b.submitted_at,
        "items": rows,
        "mine": b.uploader_id == op.viewer,
    }
    if op.manager or result["mine"]:
        result.update(
            task_id=b.task_id,
            expires_at=b.expires_at,
            uploader_id=b.uploader_id,
            uploader_role=b.uploader_role,
            prior_submission_id=b.prior_submission_id,
            grant_id=b.grant_id,
            uploader_name=op.query(
                """SELECT a.display_name FROM case_member m JOIN firm_member f ON m.membership_id=f.id
              JOIN account a ON f.account_id=a.id WHERE m.id=:u""",
                u=b.uploader_id,
            ).scalar(),
        )
    return result


def batches(op):
    from .team import page

    args = {"firm": op.scope["firm"], "cid": op.cid, "viewer": op.viewer}
    sql = """SELECT b.id,b.submission_no,b.state,b.revision,b.created_at,b.submitted_at
        FROM intake_submission b WHERE b.case_id=:cid AND b.firm_id=:firm"""
    if not op.manager:
        clauses = []
        for name, g in op.grants.items():
            args[name] = g.id
            restriction = (
                "b.uploader_id=:viewer AND b.state IN ('uploading','submitted')"
                if name == "upload"
                else "b.state='submitted'"
            )
            col = "i.prior_item_id" if name == "upload" else "i.id"
            clauses.append(f"""({restriction} AND EXISTS (SELECT 1 FROM case_grant g LEFT JOIN grant_object x ON g.id=x.grant_id
                WHERE g.id=:{name} AND i.sensitivity=ANY(g.levels) AND
                (g.scope_kind='case' OR x.item_id={col} OR x.task_id=b.task_id)))""")
        sql += (
            " AND EXISTS(SELECT 1 FROM intake_item i WHERE i.submission_id=b.id AND ("
            + " OR ".join(clauses)
            + "))"
        )
    for key in ("task_id", "state"):
        if value := op.body.get(key):
            args[key] = as_id(value, 400) if key == "task_id" else value
            sql += f" AND b.{key}=:{key}"
    return page(
        op.ctx,
        op.case,
        "intake",
        args,
        sql,
        "b.created_at DESC,b.id DESC",
        op.body["limit"],
        op.body["cursor"],
    )
