"""隔离库百页已解析版本更新。重复测同一文件，每轮换新版本，检查向量确已替换。"""

from math import ceil
from time import perf_counter

from caseaxis.retrieval_vector import Store
from sqlalchemy import text

from database.migrate import migrate
from tests.benchmark_retrieval_independent import PAGES, document, index
from tests.test_org_library import make_unit
from tests.test_parsing import receive

# 隔离库预置已解析短文本的下一版本，沿用同一内容、原件与定位。让数据库触发真实队列。
NEXT_VERSION = """
INSERT INTO content_unit_version
(firm_id,case_id,chain_id,revision,previous_id,author_id,items,deps,state,payload,anchor_id)
SELECT firm_id,case_id,chain_id,revision+1,id,author_id,items,deps,'人工校正',payload,anchor_id
FROM content_unit_version WHERE revision=:rev AND items[1]=:item
"""
BOX = [0.06, 0.18, 0.86, 0.055]


def check_keys(runtime, store, old):
    with runtime.db.begin() as db:
        keys = set(
            db.scalars(
                text("SELECT vector_key FROM retrieval_window WHERE model IS NOT NULL")
            )
        )
        assert (
            db.scalar(text("SELECT count(*) FROM retrieval_job WHERE state='ready'"))
            == 1
        )
        assert db.scalar(text("SELECT count(*) FROM invocation_log")) == 0
    assert len(keys) == 100 and old.isdisjoint(keys)
    assert store.existing(sorted(old | keys)) == keys
    return keys


def p95(values):
    return round(sorted(values)[ceil(0.95 * len(values)) - 1], 3)


def test_reindex(accounts, space, runtime, monkeypatch):
    name, _ = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "v13_retrieval")
    store = Store(name)
    lead, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [("更新百页.pdf", document())]
    )
    org = root.removesuffix("/parsing") + "/organization"
    item = body["items"][0]["item_id"]
    base = org + "/retrieval/"
    for n, quote in enumerate(PAGES, 1):
        make_unit(lead, org, item, page=n, quote=quote, box=BOX)
    try:
        start = perf_counter()
        cold = index(runtime, lead, base) - start
        print("initial", round(cold, 3), flush=True)
        before = check_keys(runtime, store, set())
        times = []
        for rev in range(1, 21):
            start = perf_counter()
            with runtime.db.begin() as db:
                count = db.execute(
                    text(NEXT_VERSION), {"rev": rev, "item": item}
                ).rowcount
                assert count == 100
            times.append(index(runtime, lead, base) - start)
            before = check_keys(runtime, store, before)
            print("update", rev, round(times[-1], 3), flush=True)
        print("warm_p95", p95(times), "combined_p95", p95([cold, *times]), flush=True)
    finally:
        store.call("collections/drop")
