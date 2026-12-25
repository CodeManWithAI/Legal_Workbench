"""临时测试库中模拟浏览器断开、并发发起、旧版本恢复和权限变化。"""

from caseaxis import case_conflicts, conflict_progress
from sqlalchemy import text

from tests.test_batch_facts import workspace
from tests.test_case_conflicts import prepare
from tests.test_intake_flow import data, headers


def test_restore_and_coalesce(kit, runtime, monkeypatch):
    lead, assistant, _, root, _, _ = kit
    prepare(kit)
    version = workspace(lead, root)["version"]
    body = {"version": version}
    status = root + "/facts/conflict-status"
    start = root + "/facts/check-conflicts"

    def read():
        return data(lead.client.post(status, headers=headers(lead), json=body))

    def scan(mode):
        return data(lead.client.post(start, headers=headers(lead), json={**body, "mode": mode}))

    assert read()["state"] == "idle"
    assert scan("recover")["state"] == "idle"
    monkeypatch.setattr(case_conflicts.semantic_input, "mining_related", lambda *a: ({}, None))
    original = data(lead.client.post(start, headers=headers(lead), json=body))
    assert read()["state"] == "recoverable"
    saved = []
    with monkeypatch.context() as patch:
        patch.setattr(conflict_progress.Scan, "finish", lambda self, fn: saved.append((self, fn)))
        job = scan("recover")
        assert job["restoring"] and job["state"] == "running"
        task, complete = saved[0]
        task.progress("compare", 2, 3)
        assert read()["done"] == 2
        assert scan("start")["id"] == scan("recover")["id"] == job["id"]
        assert len(saved) == 1
        assert assistant.client.post(status, headers=headers(assistant), json=body).status_code in (403, 404)
    task.finish(complete)
    done = read()
    assert done["id"] == job["id"] and done["state"] == "done"
    assert done["report"] == original
    assert scan("recover") == done
    assert lead.client.post(status, headers=headers(lead), json={"version": "old"}).status_code == 412
    assert runtime.cache.ttl(task.key) in range(1, conflict_progress.RESULT_TTL + 1)
    raw = runtime.cache.get(task.key)
    assert "交易" not in raw and original["pairs"][0]["facts"][0] not in raw
    second = scan("start")
    assert second["id"] != job["id"] and read()["state"] == "done"
    assert not task.publish()
    assert read()["id"] == second["id"]
    with runtime.db.connect() as db:
        assert db.scalar(text("""SELECT count(*) FROM case_audit
            WHERE action='org_check_case_conflicts' AND outcome='ok'""")) == 3
    # 无结果缓存且末次审计已有后台执行标记时，不能循环重算。
    runtime.cache.delete(task.key)
    assert read()["state"] == "idle"
