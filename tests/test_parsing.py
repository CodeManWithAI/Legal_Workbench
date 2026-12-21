"""在逐用例新建的案件中核对业务解析。文件安全服务独立由 --live 覆盖。"""

from uuid import uuid4

import pytest
from caseaxis import ai_dispatch, inspection, parse_formats, parse_jobs, worker
from sqlalchemy import text

from tests.test_case_commands import new
from tests.test_intake_flow import (
    data,
    group,
    headers,
    info,
    manifest,
    post,
    prepared,
    submit,
)
from tests.test_intake_originals import row


def receive(accounts, runtime, monkeypatch, files=None):
    b, a, c, _ = group(accounts)
    files = files or [
        ("借款.txt", "借条\n张三向李四借款500000元，2026年1月1日归还。".encode())
    ]
    # 仅替换操作系统防护。上传、合并、格式检查、对象存储和实际解析不替换。
    monkeypatch.setattr(inspection, "defender", lambda path: ("ACCEPTED", None))
    path, items = prepared(a, c, manifest(b, files), files)
    submit(a, path)
    for _ in files:
        assert worker.process_one(runtime)
    for p in items:
        r = row(b, p)
        assert r["state"] == "ACCEPTED", r.get("failure_code")
        post(
            b,
            p + "/source-check",
            {
                "file_version_id": r["file_version_id"],
                "reason": "合成样本",
                "decision": "CHECKED",
            },
            r["revision"],
        )
    root = c + "/parsing"
    options = info(b, root + "/options")
    assert options["enabled"] and all(i["can_start"] for i in options["items"])
    body = {
        "local_only": True,
        "items": [
            {
                k: r[k]
                for k in ("item_id", "file_version_id", "revision", "source_revision")
            }
            for r in options["items"]
        ],
    }
    return b, a, root, body, items


def start(b, root, body):
    h = headers(b)
    send = lambda: b.client.post(root + "/batches", headers=h, json=body)
    result = data(send(), 202)
    assert data(send(), 202) == result
    return result


def test_batch(accounts, runtime, space, monkeypatch):
    if not all(p.is_file() for p in parse_formats.executor("txt")):
        pytest.skip("需要本地解析环境")
    b, a, root, body, _items = receive(accounts, runtime, monkeypatch)
    assert (
        a.client.post(root + "/batches", headers=headers(a), json=body).status_code
        == 403
    )
    bad = dict(
        body, items=body["items"] + [dict(body["items"][0], item_id=str(uuid4()))]
    )
    assert (
        b.client.post(root + "/batches", headers=headers(b), json=bad).status_code
        == 404
    )
    expired = dict(body, items=[dict(body["items"][0], revision=1)])
    assert (
        b.client.post(root + "/batches", headers=headers(b), json=expired).status_code
        == 412
    )
    with runtime.db.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM parse_input")) == 0
    out = start(b, root, body)
    run = out["runs"][0]["id"]
    url = root + "/runs/" + run
    assert info(b, url)["status"] == "QUEUED"
    assert info(b, root + "/batches/" + out["id"])["runs"][0]["id"] == run
    assert (
        b.client.post(root + "/batches", headers=headers(b), json=body).status_code
        == 409
    )
    assert b.client.get(new(b) + "/parsing/runs/" + run).status_code == 404
    with runtime.db.begin() as db:
        assert not ai_dispatch.outgoing(db) and not ai_dispatch.claim(db)
        assert (
            db.scalar(
                text("SELECT count(*) FROM budget_hold WHERE run_id=:r"), {"r": run}
            )
            == 3
        )
    assert parse_jobs.process_one(runtime)
    r = info(b, url)
    assert r["status"] == "SUCCEEDED", (r["status"], r["issues"])
    assert len(r["units"]) == 2
    assert r["units"][1]["location"]["line"] == 2
    assert "500000" in r["units"][1]["text"]
    assert info(b, root + "/health")["complete"] == 1
    q = r["units"][1]["review"]
    base = root + "/reviews/" + q["id"]
    assert (
        a.client.post(base + "/claim", headers=headers(a, 1), json={}).status_code
        == 403
    )
    post(b, base + "/claim", {}, 1)
    assert (
        b.client.post(base + "/claim", headers=headers(b, 1), json={}).status_code
        == 412
    )
    post(b, base + "/suggestions", {"text": "建议复核金额"}, 2)
    decision = post(
        b,
        base + "/decisions",
        {"text": "核对后金额500000元", "reason": "已核对原件", "decision": "ACCEPT"},
        3,
    )
    assert decision["unit_id"]
    assert info(b, url)["units"][1]["review"]["status"] == "ACCEPT"
    org = root.removesuffix("/parsing") + "/organization"
    d = info(b, org + "/items/" + body["items"][0]["item_id"])
    auto = next(u for u in d["records"] if u.get("source") == "AUTO")
    assert auto["author"] == "自动解析" and auto["page"] is None
    post(
        b,
        org + "/items/" + d["id"] + "/reviews",
        {
            "file_version_id": d["file_version_id"],
            "unit_id": decision["unit_id"],
            "reason": "逐件核实",
            "decision": "纳入",
        },
        d["revision"],
    )
    again = post(b, url + "/reparse", {}, r["revision"])
    assert info(b, root + "/runs/" + again["id"])["previous_id"] == run
    post(b, root + "/runs/" + again["id"] + "/cancel", {}, again["revision"])
    assert not parse_jobs.process_one(runtime)
    with runtime.db.connect() as db:
        assert (
            db.scalar(
                text("SELECT sum(amount) FROM usage_entry WHERE run_id=:r"), {"r": run}
            )
            == 0
        )
        assert db.scalar(text("SELECT count(*) FROM work_result")) == 1
        assert (
            db.scalar(text("SELECT count(*) FROM invocation_log WHERE mode<>'local'"))
            == 0
        )


def test_late(accounts, runtime, monkeypatch):
    b, _a, root, body, items = receive(accounts, runtime, monkeypatch)
    out = start(b, root, body)
    url = root + "/runs/" + out["runs"][0]["id"]
    lease = parse_jobs.claim(runtime)
    with runtime.db.begin() as db:
        assert parse_jobs.begin(db, lease)
    r = row(b, items[0])
    post(
        b,
        items[0] + "/source-check",
        {
            "file_version_id": r["file_version_id"],
            "reason": "重核",
            "decision": "RETURN",
        },
        r["revision"],
    )
    with runtime.db.begin() as db:
        assert not parse_jobs.finish(db, lease, {"units": []})
    assert info(b, url)["status"] == "BLOCKED"
    assert not info(b, url)["units"]
