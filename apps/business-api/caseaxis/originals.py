"""逐件复核资格。原件仅按固定存储版本读出。"""

from fastapi.responses import Response

from .access import as_id
from .intake_access import Transfer, denied
from .operations import conflict, fields, invalid, string
from .protocol import Problem
from .vault import Vault, digest


def ready(op):
    i = op.item
    if i.state != "ACCEPTED" or i.blocked_at or not i.file_version_id:
        raise Problem(409, "NOT_READY")


def require(op, action):
    if not op.permits(action, op.item.sensitivity, op.batch.task_id, op.item.id):
        denied()
    ready(op)


def original(op):
    require(op, "read_original")
    i = op.item
    if as_id(op.body["file_version_id"]) != i.file_version_id:
        raise Problem(404)
    asset = op.query(
        """SELECT a.object_key,a.object_version,v.sha256,v.size_bytes FROM object_asset a
        JOIN file_version v ON a.file_version_id=v.id WHERE v.id=:v AND a.case_id=:cid
        AND a.scan_state='ACCEPTED'""",
        v=i.file_version_id,
    ).one_or_none()
    if not asset or (asset.sha256, asset.size_bytes) != (i.sha256, i.size_bytes):
        raise Problem(503)
    if op.io is None:

        def fetch():
            data = Vault(op.ctx.rt).read(asset.object_key, asset.object_version, i.size_bytes)
            if len(data) != i.size_bytes or digest(data) != i.sha256:
                raise Problem(503)
            return data

        return Transfer(fetch)
    op.meta.update(version=str(i.file_version_id))
    return Response(
        op.io,
        media_type="application/octet-stream",
        headers={
            "X-File-SHA256": i.sha256,
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
        },
    )


def source_check(op):
    fields(op.body, ["file_version_id", "decision", "reason"])
    op.match(op.item.revision)
    choice = op.body["decision"]
    if op.item.file_version_id != as_id(op.body["file_version_id"], 400):
        conflict()
    if choice not in ("CHECKED", "PENDING", "RETURN") or (
        choice == "CHECKED" and op.item.unknown_reason
    ):
        invalid()
    at = op.query(
        """INSERT INTO item_review(firm_id,case_id,item_id,file_version_id,reviewer_id,decision,
        reason,item_revision,request_key) VALUES(:firm,:cid,:target,:v,:viewer,:d,:reason,:r,:key) RETURNING created_at""",
        v=op.item.file_version_id,
        d=choice,
        reason=string(op.body["reason"], 500),
        r=op.item.revision,
        key=op.key,
    ).scalar_one()
    op.query(
        "UPDATE intake_item SET revision=revision+1,source_check=:d WHERE id=:target", d=choice
    )
    if choice != "CHECKED" and op.item.source_check == "CHECKED":
        from .organization import stop_item

        stop_item(op, "来源重新核对")
    op.meta.update(version=str(op.item.file_version_id), decision=choice)
    return {"revision": op.item.revision + 1, "source_check": choice, "checked_at": at}


def reviewable(op):
    if not op.manager:
        denied()
    ready(op)


def can_organize(op):
    require(op, "organize")


def organization(op):
    fields(op.body, ["category", "notes"])
    op.match(op.item.revision)
    notes = op.body["notes"]
    op.query(
        "UPDATE intake_item SET category=:cat,notes=:notes,revision=revision+1 WHERE id=:target",
        cat=string(op.body["category"], 60),
        notes=string(notes, 500) if notes != "" else "",
    )
    return {"revision": op.item.revision + 1}


def reporter(op):
    from .batches import own

    if op.batch.state != "submitted" or not (op.manager or own(op, op.batch, op.item)):
        denied()


def report_misfile(op):
    fields(op.body, ["reason"])
    op.match(op.item.revision)
    if op.item.blocked_at:
        conflict()
    reason = string(op.body["reason"], 300)
    op.query(
        """UPDATE intake_item SET state='BLOCKED',blocked_at=:now,revision=revision+1 WHERE id=:target"""
    )
    op.query(
        """INSERT INTO case_task(firm_id,case_id,owner_id,kind,title,related_id)
        SELECT :firm,:cid,id,'misfile',:title,:target FROM case_member WHERE case_id=:cid AND active AND is_lead""",
        title="误传核查 · " + reason,
    )
    from .organization import stop_item

    stop_item(op, "误传封锁")
    return {"state": "BLOCKED", "revision": op.item.revision + 1}
