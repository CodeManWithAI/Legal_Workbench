"""EW-G 不启用模型网关，停用及恢复解析，核对旧引用、原件及计费。"""

from hashlib import sha256

from caseaxis import parse_jobs, semantic_dispatch, semantic_input
from sqlalchemy import text

from database.migrate import migrate
from tests import test_parsing as parsing
from tests.test_case_commands import data, headers, info
from tests.test_intake_flow import manifest
from tests.test_org_drafts import approve, submit_draft
from tests.test_parsing import receive, start


def first_l1(*args):
    body = manifest(*args)
    body["items"][0]["sensitivity"] = "L1"
    return body


def test_local_resume(accounts, runtime, monkeypatch, space):
    calls = []

    def offline(*args, **kw):
        calls.append(args[0])
        raise OSError("无语义服务")

    monkeypatch.setattr(semantic_input, "gateway", offline)
    monkeypatch.setattr(parsing, "manifest", first_l1)
    monkeypatch.delenv("CASEAXIS_EVIDENCE_CLOUD", raising=False)
    raw = "说明首行。\n另附补充记录。\n我下周还款。".encode()
    b, _, root, body, paths = receive(
        accounts, runtime, monkeypatch, [("附记.txt", raw)]
    )
    assert info(b, root + "/options")["local_only"] is True
    assert (
        b.client.post(
            root + "/batches", headers=headers(b), json=dict(body, local_only=False)
        ).status_code
        == 422
    )
    url = root + "/runs/" + start(b, root, body)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    run = info(b, url)
    assert run["actual_cost"] == "0"
    assert not run["passages"][-1]["parts"][0]["eligible"]
    org = root.removesuffix("/parsing") + "/organization"
    item = org + "/items/" + run["item_id"]
    original = paths[0] + "/original?file_version_id=" + run["file_version_id"]

    def submit(res, idx):
        u = res["units"][idx]
        return b.client.post(
            item + "/batch-reviews",
            headers=headers(b, res["item_revision"]),
            json={
                "run_id": res["id"],
                "source_revision": res["source_revision"],
                "file_version_id": res["file_version_id"],
                "selected": [{"id": u["id"], "revision": u["review"]["revision"]}],
                "reason": "核对附页",
            },
        )

    first = data(submit(run, 0))
    accepted = first["versions"][run["units"][0]["id"]]
    submitted = approve(b, org, submit_draft(b, org, [[accepted]]))
    ref_id = info(b, org + "/entries/" + submitted["entries"][0])["record"]["parts"][0][
        "id"
    ]
    ref = org + "/refs/" + ref_id
    old = info(b, ref)["part"]
    assert old["quote"] == "说明首行。"
    checksum = sha256(raw).digest()
    assert sha256(b.client.get(original).content).digest() == checksum
    # 在已有正式引用的隔离库上升级，开启后重放旧解析完成事件也不能补跑。
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v12_semantic")
    policy = root.removesuffix("/parsing") + "/semantic-policy"
    assert not info(b, policy)["enabled"]
    with runtime.db.connect() as db:
        lease = db.execute(
            text("""SELECT a.lease_id FROM work_attempt a
                JOIN work_unit w ON a.unit_id=w.id WHERE w.run_id=:run"""),
            {"run": run["id"]},
        ).scalar_one()
    with monkeypatch.context() as hybrid:
        hybrid.setenv("CASEAXIS_EVIDENCE_CLOUD", "hybrid-l1")
        for revision, enabled in enumerate((True, False)):
            saved = data(
                b.client.put(
                    policy,
                    json={"enabled": enabled, "case_limit": "10", "item_limit": "1"},
                    headers=headers(b, revision),
                )
            )
            assert saved["enabled"] is enabled
            semantic_dispatch.completed(runtime, lease)
            assert not info(b, url).get("semantic_notes")
            assert info(b, ref)["part"] == old
            assert sha256(b.client.get(original).content).digest() == checksum
    with monkeypatch.context() as env:
        env.setenv("CASEAXIS_PARSING", "0")
        assert not info(b, root + "/options")["enabled"]
        assert submit(info(b, url), 1).status_code == 404
        assert info(b, ref)["part"] == old
        assert sha256(b.client.get(original).content).digest() == checksum
    assert info(b, root + "/options")["enabled"]
    assert not parse_jobs.process_one(runtime)
    assert submit(run, 1).status_code == 412
    again = data(submit(info(b, url), 1))
    material = next(r for r in info(b, item)["records"] if r["id"] == again["id"])
    assert material["units"] == [accepted, again["versions"][run["units"][1]["id"]]]
    assert (
        info(b, ref)["part"] == old
        and sha256(b.client.get(original).content).digest() == checksum
    )
    assert not calls
    with runtime.db.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM semantic_job")) == 0
        assert db.scalar(text("SELECT count(*) FROM semantic_candidate")) == 0
        assert db.scalar(text("SELECT count(*) FROM ai_run")) == 1
        assert (
            db.scalar(text("SELECT count(*) FROM invocation_log WHERE mode!='local'"))
            == 0
        )
        assert db.scalar(text("SELECT coalesce(sum(amount),0) FROM usage_entry")) == 0


def test_mixed_budget_stays_local(accounts, runtime, monkeypatch, space):
    """新件 L1 限额不足时只可本地估价。L2 连估价输入都不产生。"""
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v12_semantic")
    team = parsing.group(accounts)
    lead, _, case, _ = team
    events = []

    def estimate_only(command, packet, timeout, *, allow_hybrid=False):
        events.append((command, packet["mode"], packet["lines"], allow_hybrid))
        return {
            "model": semantic_dispatch.policy.MODEL,
            "prompt": semantic_dispatch.policy.PROMPT,
            "upper": "0.02",
        }

    monkeypatch.setattr(semantic_input, "gateway", estimate_only)
    monkeypatch.setattr(parsing, "manifest", first_l1)
    monkeypatch.setattr(parsing, "group", lambda _: team)
    monkeypatch.setenv("CASEAXIS_EVIDENCE_CLOUD", "hybrid-l1")
    path = case + "/semantic-policy"
    settings = {"enabled": True, "case_limit": "10", "item_limit": "0.01"}
    assert data(lead.client.put(path, json=settings, headers=headers(lead, 0)))[
        "enabled"
    ]
    files = [("甲.txt", "我付了100元。".encode()), ("乙.txt", "我付了200元。".encode())]
    _, _, root, body, _ = receive(accounts, runtime, monkeypatch, files)
    runs = start(lead, root, body)["runs"]
    assert len(runs) == 2
    for _ in runs:
        assert parse_jobs.process_one(runtime)
    for run in runs:
        view = info(lead, root + "/runs/" + run["id"])
        assert view["status"] == "SUCCEEDED" and view["actual_cost"] == "0"
        assert not view["semantic_notes"] and not view["semantic_usage"]["measured"]
    assert events == [("workflow_semantics.py", "estimate", ["我付了100元。"], False)]
    with runtime.db.connect() as db:
        assert (
            db.scalar(
                text("SELECT count(*) FROM semantic_job WHERE case_id=:cid"),
                {"cid": case.rsplit("/", 1)[-1]},
            )
            == 0
        )
