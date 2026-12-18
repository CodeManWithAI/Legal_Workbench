"""仅由当前上传者持有的短会话可写入分片。"""

from datetime import timedelta
from uuid import uuid5

from .access import as_id
from .batches import task, upload, used
from .intake_access import LIMITS, Transfer, denied, quota
from .operations import conflict, digest, fields, invalid
from .protocol import Problem
from .vault import Vault
from .vault import digest as checksum


def owner(op):
    if op.batch.uploader_id != op.viewer:
        raise Problem(404)
    upload(op)
    g = op.grants.get("upload")
    op.grant = None if op.manager else g.id
    if (
        op.grant
        and not op.query(
            """WITH RECURSIVE prior AS (
            SELECT id,prior_grant_id FROM case_grant WHERE id=:g
            UNION ALL SELECT g.id,g.prior_grant_id FROM case_grant g
            JOIN prior p ON p.prior_grant_id=g.id WHERE g.state='confirmed')
            SELECT 1 FROM prior WHERE id=:origin""",
            g=op.grant,
            origin=op.batch.grant_id,
        ).scalar()
    ):
        denied(True)
    if any(
        not op.permits("upload", i.sensitivity, op.batch.task_id, i.prior_item_id) for i in op.items
    ):
        denied(True)
    if op.batch.state in ("paused", "isolated"):
        denied(True)
    if op.batch.state != "submitted":
        if op.batch.expires_at <= op.now:
            conflict()
        task(op, op.batch.task_id)
        quota(
            len(op.items) <= LIMITS["max_items"]
            and op.batch.total_bytes <= LIMITS["max_batch"]
            and all(i.size_bytes <= LIMITS["max_file"] for i in op.items)
            and used(op) <= LIMITS["max_case"]
        )


def binding(op):
    return digest([op.ctx.sid, str(op.viewer)])


def writable(op):
    owner(op)
    if op.batch.state != "uploading" or op.item.state != "UPLOADING":
        conflict()


def parts(op):
    op.query("""UPDATE upload_part SET state='expired' WHERE item_id=:target
        AND state='live' AND expires_at<=:now""")
    return op.query(
        """SELECT * FROM upload_part WHERE item_id=:target AND state='live' ORDER BY part_no"""
    ).all()


def session(op, sid):
    s = op.query(
        """SELECT * FROM upload_session WHERE id=:sid AND item_id=:target
        AND owner_id=:viewer AND active AND expires_at>:now AND binding=:binding""",
        sid=as_id(sid, 400),
        binding=binding(op),
    ).one_or_none()
    if not s or s.grant_id != op.grant:
        denied(True)
    return s


def upload_session(op):
    fields(op.body, [])
    sid = uuid5(op.key, binding(op) + op.path)
    if op.old is None:
        op.query("UPDATE upload_session SET active=false WHERE item_id=:target AND active")
        op.query(
            """INSERT INTO upload_session(id,firm_id,case_id,item_id,owner_id,grant_id,binding,part_size,expires_at)
          VALUES(:sid,:firm,:cid,:target,:viewer,:g,:binding,:size,:until)""",
            sid=sid,
            g=op.grant,
            binding=binding(op),
            size=LIMITS["part_size"],
            until=min(op.batch.expires_at, op.now + timedelta(minutes=LIMITS["session_minutes"])),
        )
    s = session(op, sid)
    return {
        "session_id": s.id,
        "part_size": s.part_size,
        "expires_at": s.expires_at,
        "received_parts": [p.part_no for p in parts(op)],
    }


def save_part(op):
    r = op.ctx.request
    s = session(op, r.path_params["sid"])
    n = int(r.path_params["n"])
    buf = r.state.chunk
    size = min(s.part_size, op.item.size_bytes - (n - 1) * s.part_size)
    if n < 1 or size <= 0:
        invalid()
    if buf is None or len(buf) != size or r.headers.get("X-Part-SHA256") != checksum(buf):
        raise Problem(422, "HASH_MISMATCH")
    value = checksum(buf)
    existing = next((p for p in parts(op) if p.part_no == n), None)
    if existing:
        if existing.checksum != value:
            raise Problem(409, "PART_CONFLICT")
        # 复用已接收分片时，沿用首次成功事件。
        op.old = {"part_no": n, "checksum": value}
    elif op.io is None:
        return Transfer(lambda: Vault(op.ctx.rt).put("parts", buf)[0])
    else:
        op.query(
            """INSERT INTO upload_part(firm_id,case_id,item_id,session_id,part_no,size_bytes,
           checksum,object_key,expires_at) VALUES(:firm,:cid,:target,:sid,:n,:size,:value,:key,:until)""",
            sid=s.id,
            n=n,
            size=size,
            value=value,
            key=op.io,
            until=op.batch.expires_at,
        )
    op.meta.update(part=n, size=size)
    return {"part_no": n, "checksum": value}


def merge(op):
    writable(op)
    fields(op.body, ["session_id", "part_count", "sha256"])
    s = session(op, op.body["session_id"])
    op.match(op.item.revision)
    count = (op.item.size_bytes + s.part_size - 1) // s.part_size
    rows = parts(op)
    if (
        type(op.body["part_count"]) is not int
        or count != op.body["part_count"]
        or len(rows) != count
    ):
        conflict()
    if op.body["sha256"] != op.item.sha256:
        raise Problem(422, "HASH_MISMATCH")
    keys = [p.object_key for p in rows]
    if op.io is None:

        def assemble():
            vault = Vault(op.ctx.rt)
            buf = bytearray()
            for p in rows:
                block = vault.read(p.object_key, None, p.size_bytes)
                if len(block) != p.size_bytes or checksum(block) != p.checksum:
                    raise Problem(422, "HASH_MISMATCH")
                buf.extend(block)
            if len(buf) != op.item.size_bytes or checksum(buf) != op.item.sha256:
                raise Problem(422, "HASH_MISMATCH")
            return vault.put("pending", bytes(buf))[0], keys

        return Transfer(assemble)
    key, verified = op.io
    if keys != verified:
        conflict()
    op.query(
        """UPDATE intake_item SET stage_key=:key,state='MERGED',revision=revision+1
        WHERE id=:target""",
        key=key,
    )
    op.query("UPDATE upload_session SET active=false WHERE id=:sid", sid=s.id)
    return {"item_id": op.target, "state": "MERGED", "revision": op.item.revision + 1}
