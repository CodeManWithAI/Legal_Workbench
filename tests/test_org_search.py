"""验证 PostgreSQL 在可见范围内按字面检索、分组计数和翻页。"""

from caseaxis.organization import Workspace

from tests.test_intake_flow import info
from tests.test_org_access import grant
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_facts import propose
from tests.test_org_library import make_unit, review, search


def test_scoped_search(kit, monkeypatch):
    b, a, c, root, paths, items = kit
    original = info(b, root + "/items/" + items[0])
    case_items = search(b, root)
    one = search(b, root, limit=1)
    two = search(b, root, limit=1, cursor=one["next_cursor"])
    three = search(b, root, limit=1, cursor=two["next_cursor"])
    assert one["total"] == two["total"] == three["total"] == 3
    assert one["items"] + two["items"] + three["items"] == case_items["items"]
    assert three["next_cursor"] is None
    units = []
    for key, quote in zip(
        items, ["项目AbC%_\\编号'甲", "项目ABC123", "第二张独有说明"], strict=True
    ):
        unit = make_unit(b, root, key, quote=quote)
        review(b, root, key, unit)
        units.append(unit)
    assert search(b, root, query="项目abc")["total"] == 2
    old = b.client.post(
        root + "/search",
        headers=b.headers,
        json={"cursor": one["next_cursor"], "limit": 1},
    )
    assert old.status_code == 422
    entries = approve(b, root, submit_draft(b, root, [units[:1], units[1:]]))["entries"]
    ref = info(b, root + "/entries/" + entries[0])["record"]["parts"][0]["id"]
    propose(b, root, ref, "同一个项目吗")
    member = info(b, paths[0].split("/items")[0])["uploader_id"]
    grant(
        b,
        c,
        member,
        "read_original",
        {"kind": "item", "ids": items[:2], "levels": ["L2"]},
    )
    assert search(a, root)["total"] == 2
    assert search(a, root, view="entries")["total"] == 1
    for view in ("items", "entries"):
        assert search(a, root, view=view, query="第二张独有")["total"] == 0
    assert search(b, root, view="entries", query="第二张独有")["total"] == 1
    # 合并后的条目可由两份原件回查，条目按唯一 id 计数。
    assert search(b, root, query="项目abc")["total"] == 3
    assert search(b, root, view="entries", query="项目abc")["total"] == 2
    assert search(b, root, query="%_")["total"] == 1
    assert search(b, root, query="项目%123")["total"] == 0
    assert (
        search(b, root, view="entries", query="项目abc", filters={"tag": "模%"})[
            "total"
        ]
        == 0
    )
    assert search(b, root, view="items", filters={"person": "同名甲"})["total"] == 1
    queries = []
    original_query = Workspace.query

    def capture(self, sql, **params):
        if "keyword" in params:
            queries.append((sql, params))
        return original_query(self, sql, **params)

    monkeypatch.setattr(Workspace, "query", capture)
    term = "abc%_\\编号'甲"
    criteria = {
        "batch": original["submission_no"],
        "source": original["source_type"],
        "date": original["received_at"][:10],
        "type": "合同",
        "quality": "清晰",
        "tag": "模拟",
        "state": "已确认",
    }
    match = search(a, root, view="entries", query=term, filters=criteria, limit=1)
    assert match["total"] == 1 and match["items"][0]["id"] == entries[0]
    assert len(queries) == 1
    sql, params = queries[0]
    assert term not in sql and params["keyword"] == term and params["tag"] == "模拟"
    assert "FROM intake_item" in sql and "strpos(" in sql
    assert "count(*) OVER" in sql and "LIMIT :size OFFSET :start" in sql
    assert {str(x) for x in params["docs"]} == set(items[:2])
