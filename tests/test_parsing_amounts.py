"""检验相同金额出现在不同原件时，各自与另一笔金额的差异是否可回查。"""

from itertools import permutations

import pytest
from caseaxis.parsing_relations import compare_units


def entry(name, amount):
    candidate = {"kind": "AMOUNT", "normalized": amount}
    return {
        "item_id": name,
        "units": [
            {
                "id": name + "-1",
                "kind": "TEXT",
                "candidates": [candidate, dict(candidate)],
            }
        ],
    }


DOCUMENTS = (
    entry("借条", "500000"),
    entry("回单", "450000"),
    entry("聊天", "500000.00"),
)


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_each_amount_source(order):
    links = compare_units([DOCUMENTS[i] for i in order])
    pairs = [
        frozenset(link["unit_ids"])
        for link in links
        if link["kind"] == "AMOUNT_DIFFERENCE"
    ]
    assert len(pairs) == 2
    assert set(pairs) == {
        frozenset({"借条-1", "回单-1"}),
        frozenset({"聊天-1", "回单-1"}),
    }
