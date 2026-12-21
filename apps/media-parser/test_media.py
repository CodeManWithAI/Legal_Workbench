"""工程样本。真实文件测试使用 Windows 本机合成的虚构发言，不依赖外部服务。"""

import base64
import itertools
import json
import os
import socket
import subprocess
import sys

import pytest
import run
import speech
from fixtures import create
from media import ROOT, TOOLS, Media, MediaError, execute


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    folder = tmp_path_factory.mktemp("media")
    create(folder)
    return folder


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("离线识别不允许联网")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def cli(path, part):
    obj = {
        "ext": path.suffix[1:],
        "part": part,
        "attachments": [],
        "data": base64.b64encode(path.read_bytes()).decode(),
    }
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"SYSTEMROOT", "TEMP", "TMP", "PATH"}
    }
    data = subprocess.run(
        [sys.executable, "-I", ROOT / "apps/media-parser/run.py"],
        cwd=ROOT,
        input=json.dumps(obj).encode() + b"\n",
        check=True,
        timeout=180,
        capture_output=True,
        env=env,
    )
    assert not data.stderr
    return json.loads(data.stdout)


def test_cli():
    source = TOOLS / "speaker-0.wav"
    response = cli(source, "probe")
    assert len(response["parts"]) == 1
    name = response["parts"][0]
    assert response["part_seconds"][name] == 5
    unit = cli(source, name)["units"][0]
    assert unit["location"]["start_ms"] < 150
    assert "你欠我的" in unit["text"] and "20万元" in unit["text"]
    assert unit["quality"]["language"] == "zh"
    assert unit["quality"]["speaker_verified"] is False
    assert any(c.get("normalized") == "200000" for c in unit["candidates"])


@pytest.mark.parametrize("ext", ["wav", "mp3", "m4a"])
def test_audio_formats(samples, ext):
    media = Media.inspect(samples / f"speech.{ext}")
    assert abs(media.duration - 4520) <= 50
    assert abs(len(media.pcm()) / 16 - 4520) <= 50
    plan = run.probe(media)
    assert len(plan["parts"]) == 1
    unit = run.parse(media, plan["parts"][0])["units"][0]
    assert "20万元" in unit["text"]
    assert unit["location"]["end_ms"] <= media.duration
    assert unit["location"]["track"] == 0


def test_real_two_speaker_labels_and_segment_timeout(samples, monkeypatch):
    media = Media.inspect(samples / "turns.wav")
    plan = run.probe(media)
    assert len(plan["parts"]) == 4, plan
    labels = [s.split("_")[3] for s in plan["parts"]]
    assert labels == ["1", "2", "1", "2"], labels
    first, second, *_ = plan["parts"]
    one = run.parse(media, first)["units"][0]
    assert one["location"]["speaker"] == "说话人 1"
    assert "20万元" in one["text"]
    with monkeypatch.context() as ctx:

        def fail(_):
            raise MediaError("TIMEOUT")

        ctx.setattr(speech, "transcribe", fail)
        failed = run.parse(media, second)
        assert not failed["units"]
        problem = failed["issues"][0]
        assert problem["code"] == "TIMEOUT"
        assert problem["location"]["start_ms"] >= one["location"]["end_ms"]
    two = run.parse(media, second)["units"][0]
    assert two["location"]["speaker"] == "说话人 2"
    assert two["location"]["start_ms"] == problem["location"]["start_ms"]
    assert "money" in two["text"].lower()


def test_long_audio(samples):
    media = Media.inspect(samples / "long.wav")
    plan = run.probe(media)
    ranges = [(int(s.split("_")[1]), int(s.split("_")[2])) for s in plan["parts"]]
    assert len(ranges) >= 2, plan
    assert all(0 < b - a <= speech.MAX_SEGMENT_MS for a, b in ranges)
    assert all(a[1] <= b[0] for a, b in itertools.pairwise(ranges))
    assert ranges[0][0] <= 200 and ranges[-1][1] > media.duration - 950


def test_overlap_and_duplicate_boundaries():
    segments = list(
        speech.label_ranges(
            [(0, 25500), (24900, 27000)], [(0, 25000, 1), (23200, 27000, 2)]
        )
    )
    assert sum(b - a for a, b, *_ in segments) == 27000
    assert any(mixed and speaker == 0 for _, _, speaker, mixed in segments)


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("silence.wav", "SILENT_AUDIO"),
        ("silence.mp4", "SILENT_AUDIO"),
        ("silent.mp4", "NO_AUDIO_TRACK"),
        ("noise.wav", "BACKGROUND_NOISE"),
    ],
)
def test_no_spurious_voice(samples, name, code):
    plan = run.probe(Media.inspect(samples / name))
    assert code in {p["code"] for p in plan["issues"]}
    assert all(s.startswith("v_") for s in plan["parts"]), plan


def test_video_audio_and_frame_times(samples):
    path = samples / "speech.mp4"
    plan = cli(path, "probe")
    assert plan["parts"][-2:] == ["v_0_3000", "v_3000_6000"]
    assert len(plan["parts"]) == 3
    voice = cli(path, plan["parts"][0])["units"][0]
    assert voice["location"]["track"] == 1 and "20万元" in voice["text"]
    for n, word in enumerate(("还款金额200000元", "借款日期2025年3月")):
        frame = cli(path, plan["parts"][n + 1])["units"][0]
        assert frame["text"] == word
        loc = frame["location"]
        assert loc["type"] == "video" and loc["track"] == 0
        assert loc["frame_ms"] == loc["start_ms"] == n * 3000
        assert loc["end_ms"] == (n + 1) * 3000
        assert 0 < loc["x"] < 0.2 and 0.35 < loc["y"] < 0.5


def test_failed_frame_independent(samples, monkeypatch):
    media = Media.inspect(samples / "silent.mp4")
    plan = run.probe(media)
    with monkeypatch.context() as ctx:

        def fail(_):
            raise MediaError("OCR_UNAVAILABLE")

        ctx.setattr(run, "recognize_frame", fail)
        response = run.parse(media, plan["parts"][0])
        assert response["issues"][0]["code"] == "OCR_UNAVAILABLE"
    assert (
        run.parse(media, plan["parts"][1])["units"][0]["location"]["frame_ms"] == 3000
    )


def test_fail_closed(samples, tmp_path):
    path = tmp_path / "broken.wav"
    path.write_bytes(b"RIFF" + bytes(60))
    assert cli(path, "probe")["issues"][0]["code"] == "DECODE_FAILED"
    media = Media.inspect(samples / "speech.wav")
    for part in ("../wav", "a_0_999999_0_0", "a_10_8_1_0", "v_1_2"):
        assert run.parse(media, part)["issues"][0]["code"] == "INVALID_PART"
    assert run.parse(media, "a_0_2000_0_1")["issues"][0]["code"] == "OVERLAP"


def test_subprocess_timeout():
    with pytest.raises(MediaError, match="TIMEOUT"):
        execute([sys.executable, "-I", "-c", "import time; time.sleep(5)"], 0.2)
