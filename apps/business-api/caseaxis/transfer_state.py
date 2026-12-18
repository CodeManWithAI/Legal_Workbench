"""由持有案件锁的授权操作调用，历史收件永不随授权撤销。"""

from sqlalchemy import text


def change(db, cid, state, owner=None):
    args = {"cid": cid, "state": state, "owner": owner}
    where = " AND uploader_id=:owner" if owner else ""
    current = "('paused')" if state == "uploading" else "('uploading','paused')"
    ids = list(
        db.scalars(
            text(f"""UPDATE intake_submission SET state=:state,revision=revision+1
       WHERE case_id=:cid AND state IN {current} {where} RETURNING id"""),
            args,
        )
    )
    if not ids:
        return
    args["ids"] = ids
    db.execute(
        text("""UPDATE upload_session SET active=false WHERE active AND item_id IN
       (SELECT id FROM intake_item WHERE submission_id=ANY(:ids))"""),
        args,
    )
    if state == "isolated":
        db.execute(
            text("""UPDATE intake_item SET state='ISOLATED',revision=revision+1
           WHERE submission_id=ANY(:ids)"""),
            args,
        )
        db.execute(
            text("""UPDATE upload_part SET state='isolated' WHERE state='live' AND item_id IN
           (SELECT id FROM intake_item WHERE submission_id=ANY(:ids))"""),
            args,
        )
