"""使用本机合成音视频和真实解析工具验证业务流程。系统防护另行验证。"""

import pytest
from caseaxis import parse_formats, parse_jobs
from sqlalchemy import text

from tests.test_intake_flow import info
from tests.test_parsing import receive, start

NAMES = ("turns.wav", "speech.mp4", "silent.mp4", "silence.wav")
TOOLS = parse_formats.TOOLS


def requires(request):
    if not request.config.getoption("--live"):
        pytest.skip("通过 --live 启用本机合成媒体实测")
    files = [TOOLS / "fixtures" / name for name in NAMES]
    required = [
        *files,
        *parse_formats.executor("wav"),
        *parse_formats.executor("png"),
        *(
            TOOLS / name
            for name in (
                "ffmpeg.exe",
                "ffprobe.exe",
                "asr.onnx",
                "tokens.txt",
                "silero_vad.onnx",
                "speaker.onnx",
                "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
            )
        ),
    ]
    missing = [path.name for path in required if not path.is_file()]
    if missing:
        pytest.skip(
            "请按 apps/media-parser/README.md 准备本机依赖或样本，缺少 "
            + "、".join(missing)
        )
    return files


def test_real_media_pipeline(request, monkeypatch):
    files = requires(request)
    accounts = request.getfixturevalue("accounts")
    runtime = request.getfixturevalue("runtime")
    # receive 只替换 Defender。原件上传、审批、ffprobe 检查、解码与工作进程均执行真实路径。
    b, _, root, body, _ = receive(
        accounts,
        runtime,
        monkeypatch,
        [(p.name, p.read_bytes()) for p in files],
    )
    batch = start(b, root, body)
    assert len(batch["runs"]) == len(NAMES)
    count = 0
    while parse_jobs.process_one(runtime):
        count += 1
        assert count <= 39, "单个分片最多三次尝试"
    results = [info(b, root + "/runs/" + r["id"]) for r in batch["runs"]]
    items = {r["name"]: r for r in results}
    print(
        "媒体执行次数",
        count,
        "文件、状态、单元和问题",
        [
            (k, r["status"], len(r["units"]), [x["code"] for x in r["issues"]])
            for k, r in items.items()
        ],
    )
    assert set(items) == set(NAMES)
    assert all(r["status"] == "SUCCEEDED" for r in results)
    turns = sorted(items["turns.wav"]["units"], key=lambda u: u["location"]["start_ms"])
    assert len(turns) == 4
    assert [u["location"]["speaker"] for u in turns] == ["说话人 1", "说话人 2"] * 2
    assert "20万元" in turns[0]["text"]
    assert "money" in turns[1]["text"].lower()
    assert "转账" in turns[2]["text"]
    assert all(u["location"]["type"] == "audio" for u in turns)
    end = 0
    for unit in turns:
        loc = unit["location"]
        assert end <= loc["start_ms"] < loc["end_ms"] <= 18905
        end = loc["end_ms"]
    assert not items["silence.wav"]["units"]
    assert "SILENT_AUDIO" in {e["code"] for e in items["silence.wav"]["issues"]}
    for name in ("silent.mp4", "speech.mp4"):
        video = items[name]
        frames = sorted(
            (u for u in video["units"] if u["location"]["type"] == "video"),
            key=lambda u: u["location"]["start_ms"],
        )
        assert [f["text"] for f in frames] == ["还款金额200000元", "借款日期2025年3月"]
        for i, frame in enumerate(frames):
            loc = frame["location"]
            assert loc["frame_ms"] == loc["start_ms"] == 3000 * i
            assert loc["end_ms"] == 3000 * (i + 1)
            assert 0 < loc["x"] < loc["x"] + loc["w"] <= 1
            assert 0 < loc["y"] < loc["y"] + loc["h"] <= 1
        voices = [u for u in video["units"] if u["location"]["type"] == "audio"]
        if name == "speech.mp4":
            assert len(voices) == 1 and "20万元" in voices[0]["text"]
            assert voices[0]["location"]["track"] == 1
        else:
            assert not voices and "NO_AUDIO_TRACK" in {
                e["code"] for e in video["issues"]
            }
    with runtime.db.connect() as db:
        assert (
            db.scalar(text("SELECT count(*) FROM work_unit WHERE state='SUCCEEDED'"))
            == 13
        )
        assert db.scalar(text("SELECT count(*) FROM work_result")) == 13
        assert (
            db.scalar(text("SELECT count(*) FROM invocation_log WHERE mode <> 'local'"))
            == 0
        )
        assert db.scalar(text("SELECT coalesce(sum(amount),0) FROM usage_entry")) == 0


def test_retry_only_failed_speech(request, monkeypatch):
    """真实音轨、真实画面和工作进程，单独注入该音轨前 3 次调用超时。"""
    from tests.test_intake_flow import post

    path = TOOLS / "fixtures/speech.mp4"
    requires(request)
    runtime = request.getfixturevalue("runtime")
    accounts = request.getfixturevalue("accounts")
    b, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [(path.name, path.read_bytes())]
    )
    run = start(b, root, body)["runs"][0]["id"]
    url = root + "/runs/" + run
    invoke = parse_jobs.invoke
    attempts = []

    def fail_voice(rt, lease, work):
        _item, part, timeout, _ = work
        if part.startswith("a_"):
            attempts.append(part)
            assert timeout == int(5 * 1.5 + 60)
            return None, "TIMEOUT"
        return invoke(rt, lease, work)

    with monkeypatch.context() as ctx:
        ctx.setattr(parse_jobs, "invoke", fail_voice)
        for _ in range(6):
            assert parse_jobs.process_one(runtime)
        assert not parse_jobs.process_one(runtime)
    assert len(attempts) == 3 and len(set(attempts)) == 1
    before = info(b, url)
    assert before["status"] == "PARTIAL_SUCCESS"
    assert any(
        row["code"] == "TIMEOUT" and row["location"]["part"] == attempts[0]
        for row in before["issues"]
    )
    missing = next(
        row["location"] for row in before["issues"] if row["code"] == "TIMEOUT"
    )
    assert missing["type"] == "audio" and missing["end_ms"] > missing["start_ms"]
    frames = {u["id"] for u in before["units"] if u["location"]["type"] == "video"}
    assert len(frames) == 2
    post(b, url + "/retry", {"parts": [attempts[0]]}, before["revision"])
    assert parse_jobs.process_one(runtime)
    assert not parse_jobs.process_one(runtime)
    after = info(b, url)
    assert after["status"] == "SUCCEEDED" and len(after["units"]) == 3
    recovered = next(
        u["location"] for u in after["units"] if u["location"]["type"] == "audio"
    )
    assert all(missing[k] == recovered[k] for k in ("track", "start_ms", "end_ms"))
    assert any(
        u["location"]["type"] == "audio" and "20万元" in u["text"]
        for u in after["units"]
    )
    assert {
        u["id"] for u in after["units"] if u["location"]["type"] == "video"
    } == frames
    with runtime.db.connect() as db:
        deliveries = dict(
            db.execute(
                text("SELECT part, sends FROM work_unit WHERE run_id=:r"), {"r": run}
            ).all()
        )
        assert deliveries[attempts[0]] == 4
        assert sum(deliveries.values()) == 7
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM invocation_log WHERE run_id=:r AND mode <> 'local'"
                ),
                {"r": run},
            )
            == 0
        )
