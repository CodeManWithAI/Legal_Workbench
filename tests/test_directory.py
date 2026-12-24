import json
from uuid import uuid4

from caseaxis import directory, parse_jobs

from tests.test_case_commands import data, headers
from tests.test_parsing import receive, start


def test_overlap(monkeypatch):
    monkeypatch.setattr(directory.semantic_input, "related", lambda _: ({}, None))

    def make(n, text):
        return {
            "title": f"聊天截图{n}",
            "category": "聊天记录",
            "refs": [{"item": n, "text": text}],
            "basis": [],
        }

    shared = "请尽快确认已收到原件并签署回执"
    groups, versions = directory.classify(
        [
            make(2, shared + "好的"),
            make(1, "昨天" + shared),
            make(3, "另一条对话"),
            make(4, "另一条对话"),
        ]
    )
    assert not versions and len(groups) == 3
    assert [r["item"] for r in groups[0]["refs"]] == [1, 2]
    assert "疑似重复" in groups[2]["basis"][0]


def test_scope(accounts, runtime, space, monkeypatch):
    b, a, root, body, _ = receive(
        accounts,
        runtime,
        monkeypatch,
        [
            ("合卷.txt", "借款合同：材料附件。\n收据：另附回执。".encode()),
            ("新件.txt", "收件说明。".encode()),
        ],
    )
    start(b, root, body)
    assert parse_jobs.process_one(runtime)
    assert parse_jobs.process_one(runtime)

    def plan(who, scope, ids):
        return who.client.post(
            root + "/plan", headers=headers(who), json={"scope": scope, "items": ids}
        )

    ids = [i["item_id"] for i in body["items"]]
    monkeypatch.setattr(directory.semantic_input, "related", lambda _: ({}, None))
    assert plan(a, "case", []).status_code in (403, 404)
    assert plan(b, "single", [str(uuid4())]).status_code == 404
    assert plan(b, "case", ids).status_code == 422
    assert plan(b, "selection", []).status_code == 422
    assert plan(b, "single", ids).status_code == 422
    all_files = data(plan(b, "case", []), 200)
    stream = b.client.post(
        root + "/plan",
        headers={**headers(b), "Accept": "application/x-ndjson"},
        json={"scope": "case", "items": []},
    )
    assert stream.headers["content-type"].startswith("application/x-ndjson")
    frames = [json.loads(line) for line in stream.text.splitlines()]
    assert all(set(row) == {"stage", "done", "total"} for row in frames[:-1])
    assert frames[-1]["status"] == 200 and frames[-1]["result"]["data"] == all_files
    assert len(all_files["files"]) == 2 and len(all_files["groups"]) == 3
    original = directory.snapshot
    snapshots = []

    def changed(op):
        result = original(op)
        if snapshots:
            result["gaps"].append("changed")
        snapshots.append(True)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(directory, "snapshot", changed)
        stale = b.client.post(
            root + "/plan",
            headers={**headers(b), "Accept": "application/x-ndjson"},
            json={"scope": "case", "items": []},
        )
        final = json.loads(stale.text.splitlines()[-1])
        assert final["status"] == 412 and "data" not in final["result"]
    bundle = next(i for i, f in all_files["files"].items() if f["name"] == "合卷.txt")
    assert len(data(plan(b, "single", [bundle]))["groups"]) == 2
    assert len(data(plan(b, "selection", ids), 200)["groups"]) == 3
    assert all(not ref["included"] for g in all_files["groups"] for ref in g["refs"])


def test_large_plan(monkeypatch):
    calls = []

    def related(texts):
        calls.append(len(texts))
        return {}, None

    monkeypatch.setattr(directory.semantic_input, "related", related)
    groups = [
        {
            "title": f"材料{i}",
            "category": "书证",
            "refs": [{"item": i, "text": f"签收附页{i}"}],
            "basis": [],
        }
        for i in range(135)
    ]
    result, versions = directory.classify(groups)
    assert not versions and len(result) == 135
    assert [g["refs"][0]["item"] for g in result] == list(range(135))
    assert not any(g["model"] for g in result)
    assert len(calls) == 1


def test_changed_during_inference(monkeypatch):
    import pytest
    from caseaxis.protocol import Problem

    state = {"files": {}, "groups": [], "gaps": []}
    monkeypatch.setattr(directory, "snapshot", lambda op: state)
    result = directory.plan(None, None).perform()
    state["files"]["new"] = {"revision": 2}
    with pytest.raises(Problem) as error:
        directory.plan(None, result)
    assert error.value.status == 412


def test_multi_review_and_preserve(accounts, runtime, space, monkeypatch):
    b, assistant, root, body, _ = receive(
        accounts,
        runtime,
        monkeypatch,
        [
            ("微信聊天甲.txt", "附页说明请尽快确认已收到原件并签署回执".encode()),
            ("微信聊天乙.txt", "请尽快确认已收到原件并签署回执另附说明".encode()),
        ],
    )
    start(b, root, body)
    assert parse_jobs.process_one(runtime)
    assert parse_jobs.process_one(runtime)
    monkeypatch.setattr(directory.semantic_input, "related", lambda _: ({}, None))

    def plan():
        return data(
            b.client.post(
                root + "/plan", headers=headers(b), json={"scope": "case", "items": []}
            )
        )

    first = plan()
    assert len(first["groups"]) == 1
    group = first["groups"][0]
    assert len(group["refs"]) == 2 and "重叠" in group["basis"][-1]
    org = root.removesuffix("/parsing") + "/organization/"
    units = []
    for ref in group["refs"]:
        assert ref["eligible"]
        key = ref["item"]
        file = first["files"][key]
        body = {k: file[k] for k in ("run_id", "source_revision", "file_version_id")}
        body.update(
            selected=[{"id": ref["id"], "revision": ref["revision"]}],
            reason="核对合成材料",
        )
        result = data(
            b.client.post(
                org + "items/" + key + "/batch-reviews",
                headers=headers(b, file["revision"]),
                json=body,
            )
        )
        units.append(result["versions"][ref["id"]])
    assert [r["included"] for r in plan()["groups"][0]["refs"]] == units
    edited = {
        "title": "人工编排",
        "summary": "合并说明",
        "purpose": "核对回执",
        "units": units,
    }
    saved = data(
        b.client.post(
            org + "drafts",
            headers=headers(b),
            json={"submit": False, "groups": [edited]},
        ),
        201,
    )
    assert not plan()["groups"]
    current = data(
        b.client.post(org + "search", headers=headers(b), json={"view": "workspace"})
    )
    draft = next(row for row in current["records"] if row["id"] == saved["id"])
    assert all(draft["groups"][0][k] == v for k, v in edited.items())
    assert not any(row["kind"] == "entry" for row in current["records"])

    url = org + "drafts/confirm"
    direct = {"draft_id": saved["id"], "groups": [edited]}
    assert assistant.client.post(
        url, headers=headers(assistant, 1), json=direct
    ).status_code in (403, 404)
    assert b.client.post(url, headers=headers(b, 99), json=direct).status_code == 412
    # 模拟提交后、正式引用写入前纳入关系已失效，两个新版本必须一起回滚。
    from caseaxis import library

    with monkeypatch.context() as patch:
        patch.setattr(library, "part", lambda *_: library.conflict())
        assert b.client.post(url, headers=headers(b, 1), json=direct).status_code == 409
    rollback = data(
        b.client.post(org + "search", headers=headers(b), json={"view": "workspace"})
    )["records"]
    assert [r["id"] for r in rollback if r.get("topic") == "拆分"] == [saved["id"]]
    assert not any(r["kind"] == "entry" for r in rollback)
    h = headers(b, saved["revision"])
    result = data(b.client.post(url, headers=h, json=direct))
    assert result["revision"] == 3 and len(result["entries"]) == 1
    assert data(b.client.post(url, headers=h, json=direct)) == result
    assert b.client.post(url, headers=headers(b, 1), json=direct).status_code == 412
    rows = data(
        b.client.post(org + "search", headers=headers(b), json={"view": "workspace"})
    )["records"]
    assert sum(r["kind"] == "entry" for r in rows) == 1
    assert sorted(
        (r["revision"], r["state"]) for r in rows if r.get("topic") == "拆分"
    ) == [(1, "草稿"), (2, "待确认"), (3, "已确认")]
