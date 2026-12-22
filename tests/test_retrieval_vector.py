import os
from uuid import uuid4

import pytest
from caseaxis.retrieval_vector import Store, embed


def test_local_vector(request):
    if not request.config.getoption("--live") or not os.getenv(
        "CASEAXIS_TEST_RETRIEVAL"
    ):
        pytest.skip("显式启用独立 Milvus 与本地模型联验")
    store = Store("caseaxis_test_" + uuid4().hex)
    store.ensure()
    try:
        version, v = embed(
            [
                "借款是否已经交付",
                "收到了出借人转来的钱",
                "明天准备开会",
                "借款是否已经交付",
            ]
        )
        assert version
        store.put(["yes", "other", "denied"], v[1:])
        assert store.existing(["yes", "other", "missing"]) == {"yes", "other"}
        scores = store.search(v[0], ["yes", "other"])
        assert "denied" not in scores and scores["yes"] > scores.get("other", 0)
        store.remove(["yes"])
        with pytest.raises(ValueError):
            store.search(v[0], ["yes"])
    finally:
        store.call("collections/drop")
