"""仅回收本库超期的临时对象。原件及检查中的对象不参加清理。"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from .intake_access import LIMITS
from .vault import Vault


def cleanup(rt):
    with rt.db.begin() as db:
        db.execute(
            text("""UPDATE intake_submission b SET state='isolated',revision=revision+1
            WHERE state IN ('uploading','paused') AND (expires_at<=now() OR EXISTS(
            SELECT 1 FROM case_grant g WHERE g.grantee_id=b.uploader_id AND g.action='upload'
            AND g.state IN ('active','paused') AND g.valid_until<=now()))""")
        )
        db.execute(
            text("""UPDATE intake_item i SET state='ISOLATED',revision=i.revision+1 FROM intake_submission b
             WHERE b.id=i.submission_id AND b.state='isolated' AND i.state<>'ISOLATED'""")
        )
        db.execute(
            text("""UPDATE upload_session s SET active=false WHERE active AND (expires_at<=now()
             OR EXISTS(SELECT 1 FROM intake_item i WHERE i.id=s.item_id AND i.state='ISOLATED'))""")
        )
        db.execute(
            text("""UPDATE upload_part p SET state='expired' WHERE state='live' AND
            (expires_at<=now() OR EXISTS(SELECT 1 FROM intake_item i WHERE i.id=p.item_id AND i.state='ISOLATED'))""")
        )
    store = Vault(rt)
    cutoff = datetime.now(UTC) - timedelta(hours=LIMITS["retention_hours"])
    for kind in ("parts", "pending"):
        for obj in store.client.list_objects(
            store.bucket(kind), prefix=kind + "/" + store.prefix, recursive=True
        ):
            if obj.last_modified > cutoff:
                continue
            with rt.db.connect() as db:
                needed = db.scalar(
                    text("""SELECT EXISTS(SELECT 1 FROM intake_item WHERE stage_key=:key
                    AND state IN ('MERGED','SECURITY_CHECK')) OR EXISTS(SELECT 1 FROM upload_part
                    WHERE object_key=:key AND state='live' AND expires_at>now())"""),
                    {"key": obj.object_name},
                )
            if not needed:
                store.remove(obj.object_name)
