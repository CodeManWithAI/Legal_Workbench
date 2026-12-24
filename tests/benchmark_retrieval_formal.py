"""正式层手工摘录，按页纳入后复查证据包。副本第一页与正本同文。"""

from caseaxis.retrieval_vector import Store
from sqlalchemy import text

from database.migrate import migrate
from tests.benchmark_retrieval_independent import PAGES, document, evaluate, index
from tests.benchmark_retrieval_updates import BOX
from tests.test_intake_flow import info
from tests.test_org_library import make_unit, review
from tests.test_parsing import receive


def test_formal(accounts, space, runtime, monkeypatch):
    name, _ = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "v13_retrieval")
    store = Store(name)
    files = [("正本百页.pdf", document()), ("独立收件.pdf", document(PAGES[:1]))]
    lead, _, root, _, items = receive(accounts, runtime, monkeypatch, files)
    org = root.removesuffix("/parsing") + "/organization"
    base = org + "/retrieval/"
    sources = {}
    for path in items:
        key = path.rsplit("/", 1)[-1]
        doc = info(lead, org + "/items/" + key)
        copy = doc["original_name"] == "独立收件.pdf"
        for n, quote in enumerate(PAGES[:1] if copy else PAGES, 1):
            uid = make_unit(lead, org, key, page=n, quote=quote, box=BOX)
            review(lead, org, key, uid)
            sources[uid] = (
                101 if copy else n,
                {
                    "item_id": key,
                    "file_version_id": doc["file_version_id"],
                    "page": n,
                    "box": BOX,
                    "revision": 1,
                    "source": "MANUAL",
                },
            )
            if n % 25 == 0:
                print("included", n, flush=True)
    assert len(sources) == 101
    try:
        index(runtime, lead, base, review=False, size=101)
        assert info(lead, base + "status?layer=review")["eligible"] == 0
        evaluate(lead, base, sources, False)
        with runtime.db.begin() as db:
            assert db.scalar(text("SELECT count(*) FROM invocation_log")) == 0
            assert db.scalar(text("SELECT count(*) FROM retrieval_pack")) == 25
    finally:
        store.call("collections/drop")
