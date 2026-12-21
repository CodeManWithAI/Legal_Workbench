"""EW-C。真实本地合成 WAV、隔离案件和 Chrome，转写、说话人及起止时间为手工固定。

本用例检验已有转写的读取、回听和纳入，不能据此评价 ASR 或说话人识别准确率。
本地识别实测见 test_parsing_media.py。
"""

from contextlib import ExitStack

import pytest
from caseaxis import parse_formats, parse_jobs
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_browser import sign_in
from tests.test_case_ui import button, click
from tests.test_intake_flow import info
from tests.test_parsing import receive, start
from tests.test_parsing_impacts import accept_text

# 前三处同一句。换人后的一处曾单独核定，后面还有交叠和标明缺失的短间隔。
CUES = [
    (650, 1450, 1, "关于这笔", False),
    (1500, 2400, 1, "借款本金", False),
    (2450, 3550, 1, "一共20万元", False),
    (4300, 6350, 2, "对方提到了借款用途。", False),
    (6000, 7100, 1, "交叠内容待核", True),
    (8100, 9300, 1, "转账前的说明", False),
    (9800, 11000, 1, "转账后的说明", False),
]


def stored_transcript(_rt, _lease, _work):
    """仅替换解析器输出。真实入库后再打开浏览器，不启动识别进程。"""
    units = [
        {
            "kind": "TRANSCRIPT",
            "text": body,
            "location": {
                "type": "audio",
                "track": 0,
                "start_ms": begin,
                "end_ms": end,
                "speaker": f"说话人 {speaker}",
            },
            "quality": {
                "method": "ASR",
                "language": "zh",
                "precision": "utterance",
                "overlap": mixed,
                "speaker_verified": False,
                "confidence": None,
            },
            "candidates": [],
        }
        for begin, end, speaker, body, mixed in CUES
    ]
    gap = {
        "code": "MISSING_AUDIO",
        "detail": "模拟旧转写的中断，待回听核对",
        "severity": "SERIOUS",
        "location": {"type": "audio", "track": 0, "start_ms": 9350, "end_ms": 9750},
    }
    return {"units": units, "issues": [gap]}, None


def activity(runtime):
    with runtime.db.connect() as db:
        return tuple(
            db.execute(
                text("""
            SELECT (SELECT count(*) FROM parse_input), (SELECT count(*) FROM work_attempt),
                   (SELECT count(*) FROM invocation_log),
                   (SELECT count(*) FROM invocation_log WHERE mode <> 'local'),
                   (SELECT coalesce(sum(amount),0) FROM usage_entry)
        """)
            ).one()
        )


def listen(page):
    """选择句中发言，实测从句首回放到句尾自动停止，不能播到下一发言。"""
    player = page.locator("audio")
    expect(player).to_be_visible(timeout=20000)
    page.get_by_role("button").filter(has_text=CUES[1][3]).last.click()
    page.wait_for_function(
        """at => { const a = document.querySelector("audio")
          return a && a.readyState >= 1 && a.paused && !a.seeking &&
            Math.abs(a.currentTime - at) < 0.05 && a.duration > 11 }""",
        arg=CUES[1][0] / 1000,
    )
    playback(page, 0, 2)
    for pos in (3, 4, 5, 6):
        page.get_by_role("button").filter(has_text=CUES[pos][3]).last.click()
        page.wait_for_function(
            """at => { const a = document.querySelector("audio")
                return a?.paused && !a.seeking && Math.abs(a.currentTime - at) < 0.05 }""",
            arg=CUES[pos][0] / 1000,
        )

        if pos == 3:
            playback(page, 3, 3)


def playback(page, first, last):
    player = page.locator("audio")
    player.evaluate("""audio => {
        window.recordingEvents = []
        for (const event of ['play','pause']) {
            audio.addEventListener(event, () => window.recordingEvents.push([event,audio.currentTime]), {once:true})
        }
    }""")
    count = last - first + 1
    click(page, f"回听整段 · {count} 处发言")
    page.wait_for_function("() => window.recordingEvents?.length >= 2")
    (play, begin), (pause, end) = page.evaluate("window.recordingEvents")
    assert (play, pause) == ("play", "pause") and player.evaluate("a=>a.paused")
    assert begin == pytest.approx(CUES[first][0] / 1000, abs=0.1)
    assert end == pytest.approx(CUES[last][1] / 1000, abs=0.05)
    print(
        f"EW-C 手工时间，非 ASR。{count} 处回听起始与暂停位置 {begin:.3f} 至 {end:.3f} 秒"
    )


def test_previous_recording(request, monkeypatch):
    audio = parse_formats.TOOLS / "fixtures" / "turns.wav"
    if not request.config.getoption("--live"):
        pytest.skip("使用 --live 在隔离库和 Chrome 中回听本地合成音频")
    if not all(path.is_file() for path in (audio, parse_formats.TOOLS / "ffprobe.exe")):
        pytest.skip("需本地合成 turns.wav 和 ffprobe")
    monkeypatch.delenv("CASEAXIS_EVIDENCE_CLOUD", raising=False)
    accounts = request.getfixturevalue("accounts")
    runtime = request.getfixturevalue("runtime")
    space = request.getfixturevalue("space")
    assert space[0].startswith("caseaxis_test_")
    lead, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [(audio.name, audio.read_bytes())]
    )
    prior = root + "/runs/" + start(lead, root, body)["runs"][0]["id"]
    with monkeypatch.context() as local:
        local.setattr(parse_jobs, "invoke", stored_transcript)
        assert parse_jobs.process_one(runtime)
    run = info(lead, prior)
    assert run["status"] == "SUCCEEDED" and len(run["units"]) == 7
    assert [len(p["parts"]) for p in run["passages"]] == [3, 1, 1, 1, 1]
    selected = run["units"][3]
    assert selected["text"] == CUES[3][3]
    version = accept_text(lead, root, selected)
    before = activity(runtime)
    assert before == (1, 1, 1, 0, 0)
    writes = []
    errors = []
    users = {key: user.password for key, user in accounts.items()}
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    case = url + root.removeprefix("/api/v1").removesuffix("/parsing")
    with services(space[0], api, port), sync_playwright() as pw, ExitStack() as stack:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        ctx = stack.enter_context(
            browser.new_context(viewport={"width": 1400, "height": 910})
        )
        page = ctx.new_page()
        page.set_default_timeout(25000)
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        sign_in(page, users, "lead")
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "request",
            lambda req: writes.append(req.url) if req.method == "POST" else None,
        )
        page.goto(case + "?tab=证据材料库&parse=open&item=" + run["item_id"])
        panel = page.get_by_role("region", name="整理结果")
        expect(panel).to_contain_text("7 个片段 → 5 个段落", timeout=30000)
        page.reload()
        expect(panel).to_contain_text("已采纳待纳入 1 处", timeout=30000)
        listen(page)
        assert activity(runtime) == before
        page.get_by_label("筛选解析片段").fill(selected["text"])
        panel.get_by_label("选择当前范围可纳入内容").check()
        expect(panel).to_contain_text("已选 1 处 · 未选 6 处")
        panel.get_by_label("本次纳入依据").fill("仅选已回听核定的发言")
        click(panel, "批量核验并纳入")
        expect(page.get_by_label("证据名称 1")).to_have_value(audio.name, timeout=20000)
        expect(page.get_by_text("共 1 组 · 1 处原文", exact=False)).to_be_visible()
        expect(button(page, "提交律师复核")).to_have_count(0)
        expect(button(page, "确认生成证据条目")).to_be_visible(timeout=20000)
        page.get_by_placeholder("整理说明或决定依据").fill("核实回听位置及已核发言")
        click(page, "确认生成证据条目")
        expect(page.get_by_text("正式条目 · 1", exact=True)).to_be_visible(
            timeout=20000
        )
        assert not errors, errors
        assert not any(u.endswith(("/batches", "/reparse", "/retry")) for u in writes)
        assert sum(u.endswith("/batch-reviews") for u in writes) == 1
    assert activity(runtime) == before
    with runtime.db.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM parse_history")) == 1
        assert db.scalar(text("SELECT count(*) FROM evidence_version")) == 1
        assert db.scalar(text("SELECT count(*) FROM material_part")) == 1
        ref = db.execute(
            text("""
            SELECT p.unit_version_id FROM evidence_ref r JOIN material_part p ON r.part_id=p.id
        """)
        ).scalar_one()
        assert str(ref) == version
