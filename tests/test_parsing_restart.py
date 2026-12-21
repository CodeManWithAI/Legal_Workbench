"""在独立测试库中打断一次真实解析事务，等待原租约自然过期并重启工作进程。"""

import io
import multiprocessing
import re
import time
from hashlib import sha256

import pytest
from caseaxis import ai_dispatch, parse_formats, parse_jobs, worker
from caseaxis.runtime import Runtime
from sqlalchemy import text

from tests.test_intake_flow import group, info, manifest, post, prepared, submit
from tests.test_intake_originals import row
from tests.test_parsing import start


def _worker(name, channel):
    assert re.fullmatch("caseaxis_test_[0-9a-f]{32}", name)
    runtime = Runtime(name)
    if channel is not None:
        finish = parse_jobs.finish

        def before_commit(db, lease, output, **kwargs):
            assert not kwargs.get("error")
            assert finish(db, lease, output, **kwargs)
            # 真实结果及用量已写入未提交事务。只把合成材料的回调传回测试。
            channel.send((lease, output))
            channel.recv()
            raise AssertionError("应在提交前被终止")

        parse_jobs.finish = before_commit
    assert parse_jobs.process_one(runtime)
    runtime.db.dispose()
    runtime.cache.close()


def _run_worker(runtime, interrupt=False):
    ctx = multiprocessing.get_context("spawn")
    with_parent, with_child = ctx.Pipe()
    process = ctx.Process(
        target=_worker,
        args=(runtime.db.url.database, with_child if interrupt else None),
    )
    with with_parent, with_child:
        process.start()
        with_child.close()
        try:
            if interrupt:
                assert with_parent.poll(150), "未到达提交前的检查点"
                replay = with_parent.recv()
                assert process.is_alive()
                process.terminate()
                process.join(20)
                assert process.exitcode not in (None, 0)
                return replay
            process.join(150)
            assert process.exitcode == 0
        finally:
            if process.is_alive():
                process.terminate()
                process.join(20)
            process.close()


def _accept(accounts, runtime):
    from reportlab.pdfgen import canvas

    pdf = io.BytesIO()
    page = canvas.Canvas(pdf)
    for number in (1, 2):
        page.drawString(60, 650, f"Loan payment record {number}")
        page.showPage()
    page.save()
    files = [("还款记录.pdf", pdf.getvalue())]
    lead, assistant, case, _ = group(accounts)
    path, (item,) = prepared(assistant, case, manifest(lead, files), files)
    submit(assistant, path)
    assert worker.process_one(runtime)
    received = row(lead, item)
    assert received["state"] == "ACCEPTED", received.get("failure_code")
    version = received["file_version_id"]
    post(
        lead,
        item + "/source-check",
        {"file_version_id": version, "reason": "合成材料", "decision": "CHECKED"},
        received["revision"],
    )
    root = case + "/parsing"
    (option,) = info(lead, root + "/options")["items"]
    keys = ("item_id", "file_version_id", "revision", "source_revision")
    body = {"local_only": True, "items": [{k: option[k] for k in keys}]}
    receipt = start(lead, root, body)
    run = receipt["runs"][0]["id"]
    return (
        root + "/runs/" + run,
        item + "/original?file_version_id=" + version,
        pdf.getvalue(),
    )


def test_restart_before_commit(request):
    if not request.config.getoption("--live"):
        pytest.skip("独立进程中断与真实扫描随 --live 运行")
    if not all(p.is_file() for p in parse_formats.executor("pdf")):
        pytest.skip("需要本机文档解析环境")
    runtime = request.getfixturevalue("runtime")
    accounts = request.getfixturevalue("accounts")
    lead, assistant = accounts["lead"], accounts["assistant"]
    path, original, source = _accept(accounts, runtime)
    assert parse_jobs.process_one(runtime)  # 探测
    assert parse_jobs.process_one(runtime)  # 第一页
    (first,) = info(lead, path)["units"]
    assert first["location"]["page"] == 1
    lease, output = _run_worker(runtime, interrupt=True)
    assert output["units"][0]["location"]["page"] == 2
    partial = info(lead, path)
    assert partial["status"] == "RUNNING" and partial["units"] == [first]
    denied = assistant.client.get(path)
    assert denied.status_code == 403
    with runtime.db.connect() as db:
        assert db.execute(
            text("SELECT action,outcome FROM case_audit WHERE request_id=:rid"),
            {"rid": denied.json()["request_id"]},
        ).one() == ("parse_detail", "deny")
        assert db.scalar(text("SELECT count(*) FROM work_result")) == 2
        remaining = db.scalar(
            text("""SELECT extract(epoch FROM lease_until-clock_timestamp())
                 FROM work_attempt WHERE lease_id=:lease AND state='STARTED'
                 AND ended_at IS NULL"""),
            {"lease": lease},
        )
    assert 0 < remaining <= ai_dispatch.LIFETIME
    assert parse_jobs.claim(runtime) is None
    time.sleep(float(remaining) + 0.2)
    _run_worker(runtime)
    with runtime.db.begin() as db:
        assert not ai_dispatch.heartbeat(db, lease, parsing=True)
        assert not parse_jobs.finish(db, lease, output)
    assert not parse_jobs.process_one(runtime)
    result = info(lead, path)
    assert result["status"] == "SUCCEEDED" and not result["failed_parts"]
    units = sorted(result["units"], key=lambda u: u["location"]["page"])
    assert len(units) == 2 and units[0] == first
    assert units[1]["location"]["page"] == 2
    assert "Loan payment record 2" in units[1]["text"]
    reread = lead.client.get(original)
    assert reread.content == source
    assert reread.headers["X-File-SHA256"] == sha256(source).hexdigest()
    with runtime.db.connect() as db:
        assert db.execute(
            text("""SELECT w.part,a.attempt_no,a.state,a.reason,r.id IS NOT NULL
                FROM work_unit w JOIN work_attempt a ON a.unit_id=w.id
                LEFT JOIN work_result r ON r.attempt_id=a.id
                ORDER BY w.shard,a.attempt_no""")
        ).all() == [
            ("probe", 1, "SUCCEEDED", None, True),
            ("1", 1, "SUCCEEDED", None, True),
            ("2", 1, "FAILED", "TIMEOUT", False),
            ("2", 2, "SUCCEEDED", None, True),
        ]
        assert db.execute(
            text("""SELECT sum(quantity) FILTER (WHERE meter='calls'),
                sum(quantity) FILTER (WHERE meter='pages'),sum(amount) FROM usage_entry""")
        ).one() == (4, 2, 0)
        assert not db.scalar(
            text("SELECT count(*) FROM invocation_log WHERE mode<>'local'")
        )
