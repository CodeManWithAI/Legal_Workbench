"""独立库验证合同、流水、聊天、音频的真实解析定位。"""

from caseaxis import parse_jobs
from caseaxis import retrieval_index as worker
from sqlalchemy import text

from database.migrate import migrate
from tests.test_intake_flow import info, post
from tests.test_parsing import receive, start
from tests.test_parsing_media import requires
from tests.test_parsing_ui import office_files
from tests.test_retrieval import Local


def test_positions(request, tmp_path, monkeypatch):
    audio = next(p for p in requires(request) if p.name == "turns.wav")
    files = [f for f in office_files(tmp_path) if not f[0].endswith(".pdf")] + [
        (audio.name, audio.read_bytes())
    ]
    accounts = request.getfixturevalue("accounts")
    runtime = request.getfixturevalue("runtime")
    name, db = request.getfixturevalue("space")
    migrate(name, "v13_retrieval")
    lead, _, root, body, _ = receive(accounts, runtime, monkeypatch, files)
    batch = start(lead, root, body)
    for _ in range(50):
        if not parse_jobs.process_one(runtime):
            break
    runs = [info(lead, root + "/runs/" + r["id"]) for r in batch["runs"]]
    monkeypatch.setattr(worker, "Store", Local)
    monkeypatch.setattr(
        worker, "embed", lambda values: ("fixture", [[] for _ in values])
    )
    for _ in range(10):
        if not worker.process_one(runtime):
            break
    base = root.removesuffix("/parsing") + "/organization/retrieval/"
    kinds = set()
    for run in runs:
        assert run["units"], run["status"]
        for u in run["units"]:
            hit = info(lead, base + "review-source/" + u["id"])
            assert hit["location"] == u["location"] and hit["quote"] == u["text"]
            kinds.add(hit["location"]["type"])
    assert {"message", "audio", "cell", "paragraph"} <= kinds
    assert info(lead, base + "status")["eligible"] == 0
    assert info(lead, base + "status?layer=review")["ready"] == sum(
        len(r["units"]) for r in runs
    )
    unit = runs[0]["units"][0]
    post(
        lead,
        root + "/reviews/" + unit["review"]["id"] + "/decisions",
        {"decision": "REJECT", "reason": "合成驳回"},
        1,
    )
    assert lead.client.get(base + "review-source/" + unit["id"]).status_code == 404
    assert worker.process_one(runtime)
    with db.connect() as c:
        assert not c.scalar(
            text("SELECT count(*) FROM retrieval_window WHERE unit_id=:id"),
            {"id": unit["id"]},
        )
        assert not c.scalar(
            text("SELECT count(*) FROM invocation_log WHERE mode<>'local'")
        )
