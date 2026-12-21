"""同一文件版本重解析后的人工补录与自动文字对照。"""

from contextlib import ExitStack

from caseaxis import parse_jobs
from playwright.sync_api import expect, sync_playwright

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_case_ui import account, button, click
from tests.test_intake_flow import info, post
from tests.test_parsing import receive, start
from tests.test_parsing_media import requires


def test_compare_audio_supplement(request, monkeypatch):
    """AT-90 只注入一段超时，重解析后在 Chrome 比较同段与邻段。"""
    audio = next(path for path in requires(request) if path.name == "turns.wav")
    accounts = request.getfixturevalue("accounts")
    runtime = request.getfixturevalue("runtime")
    space = request.getfixturevalue("space")
    lead, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [(audio.name, audio.read_bytes())]
    )
    runs = root + "/runs/"
    prior = runs + start(lead, root, body)["runs"][0]["id"]
    invoke = parse_jobs.invoke
    failed = []

    def timeout(rt, lease, work):
        part = work[1]
        if part.startswith("a_") and (not failed or failed[0] == part):
            failed.append(part)
            return None, "TIMEOUT"
        return invoke(rt, lease, work)

    with monkeypatch.context() as ctx:
        ctx.setattr(parse_jobs, "invoke", timeout)
        while parse_jobs.process_one(runtime):
            assert len(failed) <= 3
    before = info(lead, prior)
    gap = next(i for i in before["issues"] if i["code"] == "TIMEOUT")
    review = gap["review"]
    manual = "回听原音确认该段谈论借款。"
    post(
        lead,
        root + "/reviews/" + review["id"] + "/decisions",
        {"decision": "ACCEPT", "reason": "回听核实", "text": manual},
        review["revision"],
    )
    old = info(lead, prior)
    prior_gap = next(i for i in old["issues"] if i["id"] == gap["id"])
    (event,) = prior_gap["review"]["history"]
    new = post(lead, prior + "/reparse", {}, old["revision"])
    while parse_jobs.process_one(runtime):
        pass
    latest = info(lead, runs + new["id"])
    voice = next(
        u
        for u in latest["units"]
        if u["location"]["start_ms"] == gap["location"]["start_ms"]
    )
    assert not voice["review"]["history"]
    users = {k: v.password for k, v in accounts.items()}
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    case = url + root.removeprefix("/api/v1").removesuffix("/parsing")
    with services(space[0], api, port), sync_playwright() as pw, ExitStack() as stack:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        p = account(stack, browser, url, users, "lead")
        p.goto(case + "?tab=证据材料库&parse=open&item=" + latest["item_id"])
        click(p, "与上一版比较")
        p.get_by_role("button").filter(has_text=voice["text"]).first.click()
        expect(p.get_by_test_id("parsed-text")).to_have_text(voice["text"])
        prev = p.get_by_test_id("previous-supplement")
        stamp = p.evaluate(
            "s => new Date(s).toLocaleString('zh-CN', {hour12: false})",
            event["created_at"],
        )
        for value in ("人工补录", manual, event["author"], stamp):
            expect(prev).to_contain_text(value)
        expect(button(p, "采纳")).to_be_visible()
        p.get_by_role("button").filter(has_text=old["units"][0]["text"]).first.click()
        expect(prev).to_have_count(0)
        expect(p.get_by_text("识别文字未变化。", exact=True)).to_be_visible()
