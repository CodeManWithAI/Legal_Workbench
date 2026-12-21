"""与原有核验入口互通。使用隔离案件，不启动外部模型。"""

from caseaxis import parse_jobs

from tests.test_case_commands import headers, info
from tests.test_org_library import review
from tests.test_parsing import receive, start
from tests.test_parsing_impacts import accept_text


def test_legacy_decisions_and_corrected_text(accounts, runtime, monkeypatch):
    b, _, root, body, _ = receive(
        accounts,
        runtime,
        monkeypatch,
        [
            (
                "整理验证.txt",
                "我\n有收款。\n附件已存。\n签收说明。\n证据目录。\n收件附注。".encode(),
            )
        ],
    )
    url = root + "/runs/" + start(b, root, body)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    before = info(b, url)
    org = root.removesuffix("/parsing") + "/organization"
    key = before["item_id"]
    target = org + "/items/" + key + "/batch-reviews"
    accept_text(b, root, {**before["units"][0], "text": "我没"})
    after = info(b, url)
    assert after["units"][0]["text"] == "我"
    g = after["passages"][0]
    assert g["text"] == "我没有收款。" and g["risks"]
    assert g["parts"][1]["start"] == 2 and not g["parts"][1]["eligible"]
    holds = {}
    for i, choice in enumerate(["退回", "待补", "暂缓"], 2):
        u = after["units"][i]
        uid = accept_text(b, root, u)
        if choice == "退回":
            review(b, org, key, uid)
        review(b, org, key, uid, choice)
        review(b, org, key, uid, "建议", value="后续建议")
        holds[u["id"]] = choice

    view = info(b, url)
    parts = {p["id"]: p for g in view["passages"] for p in g["parts"]}
    for uid, choice in holds.items():
        assert parts[uid]["review_decision"] == choice
        assert parts[uid]["blocked"] and not parts[uid]["eligible"]
    assert parts[view["units"][-1]["id"]]["eligible"]

    def submit(index):
        return b.client.post(
            target,
            headers=headers(b, view["item_revision"]),
            json={
                "run_id": view["id"],
                "file_version_id": view["file_version_id"],
                "source_revision": view["source_revision"],
                "reason": "核对有效版本",
                "selected": [
                    {
                        "id": view["units"][i]["id"],
                        "revision": view["units"][i]["review"]["revision"],
                    }
                    for i in index
                ],
            },
        )

    for pos in [1, 2, 3, 4]:
        assert submit([pos, 5]).status_code == 409
    assert submit([5]).status_code == 200
    review(b, org, key, parts[view["units"][2]["id"]]["accepted_id"])
    final = info(b, url)
    active = {p["id"]: p for g in final["passages"] for p in g["parts"]}
    included = active[view["units"][2]["id"]]
    assert (
        included["included"]
        and not included["eligible"]
        and "review_decision" not in included
    )
