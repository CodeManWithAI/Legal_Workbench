"""解析迁移与执行结果的归属约束。"""

import os
import time

import pytest
from caseaxis import parse_jobs, parse_limits
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_case_commands import new
from tests.test_intake_flow import headers, info
from tests.test_parsing import receive, start


def test_snapshot(accounts, runtime, monkeypatch):
    b, _, root, body, _ = receive(accounts, runtime, monkeypatch)
    first = start(b, root, body)["runs"][0]
    other = new(b).split("/")[-1]
    path = root + "/runs/" + first["id"]
    old = parse_jobs.claim(runtime)
    with runtime.db.begin() as db:
        _item, _, _, _ = parse_jobs.begin(db, old)
        db.execute(
            text(
                "UPDATE work_attempt SET lease_until=now()-interval '2 seconds' WHERE lease_id=:l"
            ),
            {"l": old},
        )
    lease = parse_jobs.claim(runtime)
    assert lease and old != lease
    with runtime.db.begin() as db:
        assert not parse_jobs.finish(db, old, {})
        assert parse_jobs.begin(db, lease)
        assert parse_jobs.finish(
            db,
            lease,
            {
                "units": [
                    {
                        "text": "核对",
                        "kind": "TEXT",
                        "location": {"type": "text", "start": 0, "end": 2, "line": 1},
                    }
                ]
            },
        )
    with runtime.db.begin() as db:
        params = {"r": first["id"], "other": other}
        for statement in [
            "UPDATE ai_run SET sample='local' WHERE id=:r",
            """INSERT INTO parse_batch(firm_id,case_id,member_id,local_only)
            SELECT firm_id,:other,member_id,true FROM ai_run WHERE id=:r""",
            """INSERT INTO content_unit_version(firm_id,case_id,items,deps,state,payload,chain_id,revision,
            previous_id,author_id,anchor_id)
            SELECT c.firm_id,c.case_id,c.items,c.deps,c.state,c.payload,c.chain_id,2,c.id,r.member_id,c.anchor_id
            FROM content_unit_version c JOIN ai_run r ON c.run_id=r.id WHERE c.run_id=:r""",
            """INSERT INTO source_anchor(firm_id,case_id,item_id,file_version_id,rotation,location)
            SELECT firm_id,case_id,item_id,file_version_id,0,jsonb_build_object('type','page')
            FROM parse_input WHERE run_id=:r""",
            """UPDATE parse_review SET claimed_at=now(),claimed_by=NULL WHERE run_id=:r""",
        ]:
            with pytest.raises(IntegrityError), db.begin_nested():
                db.execute(text(statement), params)
        assert db.scalar(text("SELECT count(*) FROM work_result")) == 1
        assert db.scalar(text("SELECT count(*) FROM parse_review")) == 1
    assert info(b, path)["status"] == "SUCCEEDED"
    assert not info(b, root.removesuffix("/parsing") + "/ai-runs/" + first["id"])[
        "synthetic"
    ]
    orphan = parse_limits.scratch(old)
    orphan.mkdir(parents=True)
    (orphan / "ended.tmp").write_text("synthetic", "utf8")
    os.utime(orphan, (time.time() - 400,) * 2)
    parse_limits.cleanup(runtime)
    assert not orphan.exists()
    assert (
        b.client.post(
            root + "/batches", headers=headers(b), json=dict(body, local_only=False)
        ).status_code
        == 422
    )
    assert (
        b.client.post(
            root + "/batches", headers=headers(b), json=dict(body, model="override")
        ).status_code
        == 400
    )


def test_format_bounds():
    from io import BytesIO
    from zipfile import ZipFile

    from caseaxis.parse_formats import check, office

    for name, body in [
        ("word/vbaProject.bin", b"blocked"),
        ("word/embeddings/obj.bin", b"data"),
        ("../invalid", b"x"),
    ]:
        output = BytesIO()
        with ZipFile(output, "w") as z:
            z.writestr(
                "[Content_Types].xml",
                b'<Types Type="wordprocessingml.document.main+xml"/>',
            )
            z.writestr("_rels/.rels", b"<Relationships/>")
            z.writestr("word/document.xml", b"<doc/>")
            z.writestr(name, body)
        assert office(output.getvalue(), "docx") == "ACTIVE_CONTENT"
    assert check(b"%PDF-not-a-text", "txt")
    assert check(b"plain", "xlsx")
    assert check(b"{}", "json")
    assert check(b"valid", "txt") is None
