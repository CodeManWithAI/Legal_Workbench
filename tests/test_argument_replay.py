"""隔离目录中的 AR13 回放。只使用固定样本和本地构造的仿真回执。"""

import importlib
import json
import os
import socket
import time
from pathlib import Path

import pytest

from tests.test_argument_trial import transport


@pytest.fixture
def replay(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/model-gateway")
    )
    r = importlib.import_module("argument_replay")
    monkeypatch.setattr(r, "ROOT", tmp_path / "ar13-synthetic-replays")
    monkeypatch.setattr(r.probe, "check_day", lambda: None)

    def forbidden(*args, **kwargs):
        pytest.fail("回放不应访问网络或凭据")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(r.probe.providers, "resolve", forbidden)
    monkeypatch.setattr(r.probe.providers, "dotenv_values", forbidden)
    return r


def save(
    r, phase="preread", statement="需核对原件。借款人已收到64万元。另有资料待查。"
):
    p = r.probe
    packet, _ = p.build(phase, p.initial_records([phase]))
    data = json.loads(p.simulated_content(phase, "clean"))
    data["records"][0]["text"] = statement
    content = json.dumps(data)
    with pytest.raises(r.protocol.ProtocolError) as problem:
        p.decode(packet, content)
    return r.capture(packet, content, problem.value)


@pytest.mark.parametrize(
    "phase", ["draft", "preread", "challenge", "response", "review"]
)
def test_replay_all_phases(replay, phase, capsys):
    r = replay
    key = save(r, phase)
    assert r.cli(["--list"]) == {"ids": [key]}
    for _ in range(2):
        result = r.cli(["--replay", key])
        assert result["same_result"] and result["current"] == "UNSUPPORTED_CLAIM"
    page = (r.ROOT / (key + ".html")).read_text(encoding="utf8")
    assert "<mark>借款人已收到64万元。</mark>" in page
    assert "PERFORMANCE" in page and "借条载明借款64万元。" in page
    assert "转账回单金额为57万元。" in page and "复现相同错误" in page
    assert not capsys.readouterr().out


@pytest.mark.parametrize(
    ("case", "code", "position"),
    [
        ("one-sided", "UNSUPPORTED_CLAIM", "第 2 条"),
        ("law-only", "UNSUPPORTED_CLAIM", "第 3 条"),
        ("duplicate", "GAP_REPEATED", "第 4 条"),
        ("omitted", "GAP_MISSING", "整份回复"),
    ],
)
def test_dedicated_gap_replay_preserves_position_and_original(
    replay, case, code, position
):
    p = replay.probe
    packet, _ = p.build("preread", {})
    content = p.simulated_content("preread", case)
    with pytest.raises(p.protocol.ProtocolError) as err:
        p.decode(packet, content)
    key = replay.capture(packet, content, err.value)
    source = replay.ROOT / (key + ".json")
    before = source.read_bytes()
    result = replay.replay(key)
    assert result["same_result"] and result["current"] == code
    page = (replay.ROOT / (key + ".html")).read_text("utf8")
    assert position in page and source.read_bytes() == before
    assert "待核差额所需原件" in page
    if case == "one-sided":
        assert (
            "<code>E01</code> 本条已引" in page and "<code>E02</code> 本条未引" in page
        )
    if case == "law-only":
        assert page.count("本条未引") == 2
    if case == "duplicate":
        assert page.count("本条已引") == 2
    if case == "omitted":
        assert "缺少独立核对意见" in page and "<blockquote></blockquote>" not in page
    if code == "UNSUPPORTED_CLAIM":
        assert "GAP_EVIDENCE" in page and "<mark>差额70000.00元待核。</mark>" in page
    else:
        assert p.protocol.MESSAGES[code] in page


def test_trial_integration_with_fake_transport(replay, monkeypatch, tmp_path, capsys):
    t = importlib.import_module("argument_trial")
    monkeypatch.setattr(t.probe, "check_day", lambda: None)
    ledger = tmp_path / "isolated.jsonl"
    monkeypatch.setitem(t.FULL_BATCHES, "full-v5", (t.EIGHTH, ledger))
    configs = {
        cap: t.providers.Config(
            t.providers.BASES[t.probe.ROUTES[cap].vendor][0], "offline-only"
        )
        for cap in t.probe.RATES
    }
    seen = []
    fake = transport(t, seen, "grounding")

    def submit(*args, **kwargs):
        result = fake(*args, **kwargs)
        result["choices"][0]["message"]["reasoning_content"] = "NEVER_SAVE_THIS"
        result["extra"] = "NEVER_SAVE_THIS"
        return result

    assert not t.run_stages(
        "full-v5", ledger=ledger, configs=configs, submit=submit, simulated=False
    )
    log = ledger.read_text()
    assert capsys.readouterr().out == log and "private-phrase" not in log
    events = [json.loads(line) for line in log.splitlines()]
    rejected = next(e for e in events if e["state"] == "rejected")
    key = rejected["replay"]
    assert key == rejected["call_id"] and len(seen) == 2
    assert len([e for e in events if e["state"] == "metered"]) == 2
    assert events[-1]["state"] == "partial"
    assert replay.replay(key)["same_result"]
    for f in replay.ROOT.iterdir():
        content = f.read_text(encoding="utf8")
        assert "private-phrase" in content
        for forbidden in (
            "NEVER_SAVE_THIS",
            "offline-only",
            "synthetic-id",
            "reasoning_content",
        ):
            assert forbidden not in content
    replay.cli(["--delete", key])
    assert not list(replay.ROOT.iterdir())
    assert ledger.read_text() == log


def test_capture_failure_keeps_metering_and_rejection(replay, capsys):
    p = replay.probe
    events = []
    cfg = p.providers.Config(
        p.providers.BASES[p.ROUTES["L3"].vendor][0], "offline-only"
    )

    def submit(*args, **kwargs):
        return {
            "model": p.ROUTES["L3"].model,
            "id": "trial-only",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": p.simulated_content("preread", "wrong-amount"),
                    },
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 30},
        }

    def failing(*args):
        raise OSError("DO_NOT_LOG")

    assert not p.metered_step(
        "preread",
        {},
        {"L3": cfg},
        submit,
        lambda **e: events.append(e),
        capture=failing,
    )
    assert [e["state"] for e in events] == ["sending", "metered", "rejected"]
    assert events[-1]["replay"] == "unavailable"
    assert events[-1]["rule"] == "AMOUNT"
    assert "DO_NOT_LOG" not in str(events) + capsys.readouterr().out


@pytest.mark.parametrize("invalid", ["sample", "unknown", "nested", "secret", "format"])
def test_no_unapproved_payloads(replay, invalid):
    p = replay.probe
    packet, _ = p.build("preread", {})
    data = json.loads(p.simulated_content("preread", "wrong-amount"))
    row = data["records"][0]
    if invalid == "sample":
        packet["context"]["claim"] = "outside-sample"
    if invalid == "unknown":
        row["reasoning_content"] = "private"
    if invalid == "nested":
        row["refs"] = [{"alias": "E01", "other": "private"}]
    if invalid == "secret":
        row["gap"] = "Bearer private"
    err = p.protocol.ProtocolError("UNSUPPORTED_CLAIM", 0, "text", rule="AMOUNT")
    with pytest.raises(ValueError):
        replay.capture(
            packet, "broken" if invalid == "format" else json.dumps(data), err
        )
    assert not replay.ROOT.exists()


def test_expiry_tamper_and_path_limits(replay, tmp_path):
    key = save(replay)
    replay.replay(key)
    source = replay.ROOT / (key + ".json")
    source.write_bytes(source.read_bytes().replace(b"PERFORMANCE", b"OTHER"))
    with pytest.raises(ValueError):
        replay.replay(key)
    other = tmp_path / "not-ours.json"
    other.write_text("keep")
    for bad in ["../not-ours", str(other), "demo", "0000000000"]:
        with pytest.raises(ValueError):
            replay.cli(["--delete", bad])
    expired = time.time() - replay.TTL - 1
    os.utime(source, (expired, expired))
    assert replay.cli(["--list"]) == {"ids": []}
    assert not list(replay.ROOT.iterdir()) and other.read_text() == "keep"


def test_changed_result_is_local_only(replay, monkeypatch):
    key = save(replay, statement="差额7万元待核。借款人已收到64万元。")
    source = replay.ROOT / (key + ".json")
    original = source.read_bytes()
    monkeypatch.setattr(
        replay.probe.roles.language, "performance_status", lambda *a: None
    )
    result = replay.replay(key)
    assert result["current"] == "PASS" and not result["same_result"]
    assert source.read_bytes() == original
    page = (replay.ROOT / (key + ".html")).read_text(encoding="utf8")
    assert "当前校验通过" in page and "PERFORMANCE" in page


def test_same_rule_at_later_sentence_is_a_changed_result(replay, monkeypatch):
    key = save(replay, statement="借款人已收到64万元。借款人已收到57万元。")
    language = replay.probe.roles.language
    original = language.performance_status

    def revised(sentence, passages):
        return None if "64万元" in sentence else original(sentence, passages)

    monkeypatch.setattr(language, "performance_status", revised)
    assert not replay.replay(key)["same_result"]
    page = (replay.ROOT / (key + ".html")).read_text(encoding="utf8")
    assert "触发位置已变化" in page and "本地回放" in page
    for number in (64, 57):
        assert f"<mark>借款人已收到{number}万元。</mark>" in page


def test_preview_escapes_untrusted_text_and_marks_demo(replay):
    key = save(replay, statement="借款人已收到64万元。<script>bad()</script>")
    replay.replay(key)
    page = (replay.ROOT / (key + ".html")).read_text(encoding="utf8")
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert replay.cli(["--demo"])["paid_calls"] == 0
    assert not (replay.ROOT / "demo.html").exists()
    assert "人工构造" in (replay.ROOT.with_name("ar13-replay") / "demo.html").read_text(
        encoding="utf8"
    )


@pytest.mark.parametrize(
    ("field", "text", "rule"),
    [
        ("gap", "差额7万元，签名待核。", "GAP_QUALIFIER"),
        ("gap", "差额8万元待核。", "AMOUNT"),
        ("text", "借款人可能已收到64万元。", "PERFORMANCE"),
        ("text", "对方已承认收到借款。", "SPEAKER"),
    ],
)
def test_trace_second_record_only(replay, field, text, rule):
    p = replay.probe
    packet, _ = p.build("preread", {})
    data = json.loads(p.simulated_content("preread", "clean"))
    data["records"].append(data["records"][0] | {field: "待补充材料。" + text})
    content = json.dumps(data)
    with pytest.raises(p.protocol.ProtocolError) as problem:
        p.decode(packet, content)
    key = replay.capture(packet, content, problem.value)
    assert replay.replay(key)["same_result"]
    page = (replay.ROOT / (key + ".html")).read_text(encoding="utf8")
    assert "第 2 条" in page and f"<mark>{text}</mark>" in page and rule in page


def test_version_change_cannot_be_reported_as_success(replay, monkeypatch):
    key = save(replay)
    monkeypatch.setitem(replay.probe.roles.VERSIONS, "preread", "C20.preread.4")
    assert replay.replay(key)["current"] == "OUTPUT_BINDING"


def test_unstructured_output_is_not_preserved(replay):
    packet, _ = replay.probe.build("preread", {})
    err = replay.protocol.ProtocolError("OUTPUT_FORMAT")
    assert replay.capture(packet, "private", err) == "not_eligible"
    assert not replay.ROOT.exists()
