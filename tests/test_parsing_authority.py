"""批次报告、重新解析及交接后的可执行操作必须与当前身份和版本一致。"""

import pytest
from caseaxis import parse_formats, parse_jobs

from tests.test_intake_flow import data, headers, info, post
from tests.test_org_access import grant
from tests.test_parsing import receive, start


def _process_batch(accounts, runtime, monkeypatch, documents):
    if not all(p.is_file() for p in parse_formats.executor("txt")):
        pytest.skip("需要本地文档解析环境")
    lead, assistant, root, body, items = receive(
        accounts, runtime, monkeypatch, [(n, t.encode()) for n, t in documents]
    )
    batch = start(lead, root, body)
    for _ in documents:
        assert parse_jobs.process_one(runtime)
    assert not parse_jobs.process_one(runtime)
    return lead, assistant, root, items, batch


def test_health_respects_visible_items(accounts, runtime, monkeypatch):
    lead, assistant, root, items, batch = _process_batch(
        accounts,
        runtime,
        monkeypatch,
        [("甲.txt", "同一份借条"), ("乙.txt", "同一份借条")],
    )
    case = root.removesuffix("/parsing")
    member = info(lead, items[0].split("/items/")[0])["uploader_id"]
    visible = items[0].split("/")[-1]
    scope = {"kind": "item", "ids": [visible], "levels": ["L2"]}
    for action in ("read_original", "edit_split"):
        grant(lead, case, member, action, scope)
    batch_path = root + "/batches/" + batch["id"]
    health_path = root + "/health?batch_id=" + batch["id"]
    full = info(lead, batch_path)
    assert len(full["runs"]) == 2
    assert full["estimated_cost"] == full["actual_cost"] == "0"
    report = info(lead, health_path)
    assert report["total"] == report["complete"] == 2
    assert {"code": "DUPLICATE", "count": 1} in report["issues"]
    # 详情不允许只读取整批中的一部分。统计则必须先按授权过滤再计数。
    assert assistant.client.get(batch_path).status_code == 404
    partial = info(assistant, health_path)
    assert partial == info(assistant, root + "/health")
    assert partial["total"] == partial["complete"] == partial["pending"] == 1
    assert not partial["issues"]
    options = info(assistant, root + "/options")["items"]
    assert [i["item_id"] for i in options] == [visible]
    run = info(assistant, root + "/runs/" + options[0]["runs"][0]["id"])
    assert "actual_cost" not in run and "estimated_cost" not in run
    assert not any(
        run[k] for k in ("can_retry", "can_reparse", "can_resume", "can_cancel")
    )


def test_cancel_reparse_keeps_old_relations_read_only(accounts, runtime, monkeypatch):
    lead, _, root, _, batch = _process_batch(
        accounts,
        runtime,
        monkeypatch,
        [
            ("借条.txt", "借款人王某，借款金额50万元。"),
            ("回单.txt", "收款人王某，转账45万元。"),
        ],
    )
    first, other = [root + "/runs/" + r["id"] for r in batch["runs"]]
    prior = info(lead, first)
    candidate = next(c for c in prior["relations"] if c["kind"] == "IDENTITY")
    assert candidate["can_decide"] and prior["can_reparse"]
    newer = post(lead, first + "/reparse", {}, prior["revision"])
    path = root + "/runs/" + newer["id"]
    current = info(lead, path)
    assert current["previous_id"] == prior["id"]
    assert current["reprocess_scope"] == "full" and current["can_cancel"]
    post(lead, path + "/cancel", {}, current["revision"])
    assert not parse_jobs.process_one(runtime)
    assert info(lead, path)["status"] == "CANCELLED"
    archived = info(lead, first)
    assert archived["units"] == prior["units"]
    assert not archived["can_reparse"]
    assert not info(lead, other)["relations"]
    refused = lead.client.post(
        root + "/relations/" + candidate["id"] + "/decisions",
        json={"decision": "CONFIRMED", "reason": "尝试确认旧版建议"},
        headers=headers(lead, candidate["revision"]),
    )
    assert refused.status_code == 404


def _failed(runtime, lead, path):
    # 只注入本地工具执行错误，使用真实队列、尝试、结果及独立会话。
    lease = parse_jobs.claim(runtime)
    with runtime.db.begin() as db:
        assert parse_jobs.begin(db, lease)
    with runtime.db.begin() as db:
        assert parse_jobs.finish(db, lease, error="TOOL_ERROR")
    failed = info(lead, path)
    assert failed["status"] == "FAILED" and failed["can_retry"]
    return failed


def _retry(actor, path, failed):
    return actor.client.post(
        path + "/retry",
        headers=headers(actor, failed["revision"]),
        json={"parts": failed["failed_parts"]},
    )


def test_retry_requires_current_run_and_owner(accounts, runtime, monkeypatch):
    lead, _, root, body, _ = receive(accounts, runtime, monkeypatch)
    case = root.removesuffix("/parsing")
    path = root + "/runs/" + start(lead, root, body)["runs"][0]["id"]
    old = _failed(runtime, lead, path)
    new = post(lead, path + "/reparse", {}, old["revision"])
    current = root + "/runs/" + new["id"]
    failed = _failed(runtime, lead, current)
    assert not info(lead, path)["can_retry"]
    assert _retry(lead, path, old).status_code == 412
    successor = accounts["successor"]
    post(
        lead,
        case + "/handover",
        {
            "new_lead_id": data(successor.session())["membership_id"],
            "reason": "模拟交接",
        },
        info(lead, case)["revision"],
        "handover",
    )
    assert _retry(lead, current, failed).status_code == 404
    inherited = info(successor, current)
    assert inherited["can_reparse"] and not inherited["can_retry"]
    assert _retry(successor, current, inherited).status_code == 412
    assert not parse_jobs.process_one(runtime)
    assert info(successor, current)["status"] == "FAILED"
