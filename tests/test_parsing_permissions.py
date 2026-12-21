"""验证授权范围、队列领取、手工修订及重复写入。"""

import json
from uuid import uuid4

import pytest
from caseaxis import parse_formats, parse_jobs
from caseaxis.operations import Operation
from sqlalchemy import text

from tests.test_intake_flow import headers, info, post
from tests.test_org_access import grant
from tests.test_org_library import search
from tests.test_parsing import receive, start


def test_audit_rollback(accounts, runtime, monkeypatch):
    b, _a, root, body, _ = receive(accounts, runtime, monkeypatch)
    record = Operation.record

    def fail(self, *args, **kwargs):
        if self.action == "parse_submit":
            raise RuntimeError("模拟审计中断")
        return record(self, *args, **kwargs)

    with monkeypatch.context() as temp:
        temp.setattr(Operation, "record", fail)
        assert (
            b.client.post(root + "/batches", headers=headers(b), json=body).status_code
            == 503
        )
    with runtime.db.connect() as db:
        for table in (
            "parse_input",
            "parse_batch",
            "work_unit",
            "ai_run",
            "ai_outbox",
            "budget_hold",
            "usage_entry",
        ):
            assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0
    key = uuid4()
    resp = b.client.post(root + "/batches", headers=headers(b, key=key), json=body)
    assert resp.status_code == 202
    assert (
        b.client.post(
            root + "/batches",
            headers=headers(b, key=key),
            json=dict(body, local_only=False),
        ).status_code
        == 409
    )
    out = resp.json()["data"]["runs"][0]
    post(b, root + "/runs/" + out["id"] + "/cancel", {}, out["revision"])


def test_review_claim(accounts, runtime, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    if not all(p.is_file() for p in parse_formats.executor("txt")):
        pytest.skip("需要本地文档工具")
    b, a, root, body, items = receive(accounts, runtime, monkeypatch)
    case = root.removesuffix("/parsing")
    uid = info(b, items[0].split("/items/")[0])["uploader_id"]
    g = grant(b, case, uid, "read_original")
    edit = grant(b, case, uid, "edit_split")
    run = start(b, root, body)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    path = root + "/runs/" + run
    r = info(a, path)
    assert "usage" not in r
    unit = r["units"][1]
    assert search(b, case + "/organization", query="500000")["total"] == 0
    q = root + "/reviews/" + unit["review"]["id"]

    def take(person):
        return person.client.post(
            q + "/claim", headers=headers(person, 1), json={}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(take, [a, b]))
        assert sorted(result) == [200, 412]
    if result[0] != 200:
        post(b, q + "/release", {}, 2)
        post(a, q + "/claim", {}, 3)
    rev = info(a, path)["units"][1]["review"]["revision"]
    assert (
        a.client.post(
            q + "/decisions",
            headers=headers(a, rev),
            json={"decision": "ACCEPT", "reason": "尝试"},
        ).status_code
        == 403
    )
    post(
        b,
        case + "/grants/" + edit["id"] + "/revoke",
        {"reason": "收回"},
        1,
        "revoke",
        edit["id"],
    )
    assert a.client.get(path).status_code == 404
    post(b, q + "/claim", {}, rev)
    out = post(
        b, q + "/decisions", {"decision": "ACCEPT", "reason": "对照原文"}, rev + 1
    )
    org = case + "/organization"
    doc = info(b, org + "/items/" + body["items"][0]["item_id"])
    assert search(b, org, query="500000")["total"] == 0
    post(
        b,
        org + "/items/" + doc["id"] + "/reviews",
        {
            "file_version_id": doc["file_version_id"],
            "unit_id": out["unit_id"],
            "decision": "纳入",
            "reason": "原文一致",
        },
        doc["revision"],
    )
    assert search(b, org, query="500000")["total"] == 1
    post(
        b,
        case + "/grants/" + g["id"] + "/revoke",
        {"reason": "收回"},
        1,
        "revoke",
        g["id"],
    )
    assert a.client.get(path).status_code == 403


def test_chat_cross_case(accounts, runtime, monkeypatch):
    if not all(p.is_file() for p in parse_formats.executor("json")):
        pytest.skip("需要本地文档工具")
    _, _, _, foreign, _ = receive(accounts, runtime, monkeypatch)
    other = foreign["items"][0]["item_id"]
    sample = {
        "version": "caseaxis.wechat.v1",
        "conversation": "模拟交流",
        "messages": [
            {
                "id": "a",
                "order": 1,
                "sender": "王某",
                "direction": "incoming",
                "time": None,
                "type": "audio",
                "text": "",
                "attachments": [other],
            }
        ],
    }
    b, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [("聊天.json", json.dumps(sample).encode())]
    )
    run = start(b, root, body)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    r = info(b, root + "/runs/" + run)
    assert r["issues"] and any("附件" in v["detail"] for v in r["issues"])
    assert other not in json.dumps(r)


def test_independent_identification(accounts, runtime, monkeypatch):
    if not all(p.is_file() for p in parse_formats.executor("txt")):
        pytest.skip("需要本地文档工具")
    docs = [
        ("借条.txt", "借款人王某，借款金额50万元。"),
        ("回单.txt", "收款人王某，转账45万元。"),
        ("聊天.txt", "王某说未收到50万元。"),
    ]
    b, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [(n, v.encode()) for n, v in docs]
    )
    batch = start(b, root, body)
    for _ in docs:
        assert parse_jobs.process_one(runtime)
    path = root + "/runs/" + batch["runs"][0]["id"]
    groups = info(b, path)["relations"]
    identity = next(c for c in groups if c["kind"] == "IDENTITY")
    assert identity["status"] == "CANDIDATE" and identity["can_decide"]
    assert any(c["kind"] == "AMOUNT_DIFFERENCE" for c in groups)
    # 无论同批三件原文的运行编号如何排序，每一件都可回到正确的差异来源。
    for run in batch["runs"]:
        detail = info(b, root + "/runs/" + run["id"])
        expected = 2 if detail["name"] == "回单.txt" else 1
        differences = [
            rel for rel in detail["relations"] if rel["kind"] == "AMOUNT_DIFFERENCE"
        ]
        assert len(differences) == expected
        assert all(run["item_id"] in rel["item_ids"] for rel in differences)
    url = root + "/relations/" + identity["id"] + "/decisions"
    post(b, url, {"decision": "CONFIRMED", "reason": "已另核主体"}, 0)
    links = info(b, path)["relations"]
    assert (
        next(c for c in links if c.get("id") == identity["id"])["status"] == "CONFIRMED"
    )
    assert {"INFORMATION_ORIGIN", "MATERIAL_ORIGIN"} <= {
        c["kind"] for c in links if c.get("status") == "CANDIDATE"
    }
    post(b, url, {"decision": "REJECTED", "reason": "另查明为同名"}, 1)
    assert (
        next(c for c in info(b, path)["relations"] if c.get("id") == identity["id"])[
            "status"
        ]
        == "REJECTED"
    )
    with runtime.db.connect() as db:
        assert not db.scalar(text("SELECT count(*) FROM fact_version"))
