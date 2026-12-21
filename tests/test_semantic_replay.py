"""EW-H 只读回放已登记的合成回执，检查业务侧复核与计费，不发起模型调用。"""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from decimal import Decimal

import pytest
from caseaxis import semantic_dispatch as dispatch
from caseaxis import semantic_input as source

from tests.test_workflow_input import _view


def test_recorded_receipts(monkeypatch):
    monkeypatch.syspath_prepend(str(source.GATEWAY))
    from gateway.semantic import local_fields
    from gateway.workflow_samples import SAMPLES
    from workflow_eval import LEDGER, LIMIT, groups

    if not LEDGER.is_file():
        pytest.skip("本机没有 EW-H 合成评测账本")
    samples = groups()  # 同时校验样本和提示模板版本
    with closing(sqlite3.connect(LEDGER.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT slot,held,paid,receipt FROM calls ORDER BY slot").fetchall()
    assert [r[0] for r in rows] == list(range(13))
    micro = Decimal("0.000001")
    spent = 0
    checked = 0
    # 保持评测时的五条固定上下文。这里不增加向量邻居，不读用户案卷。
    monkeypatch.setattr(source, "related", lambda lines: ({}, None))
    for slot, held, paid, raw in rows:
        reply = json.loads(raw)
        measured = dispatch.charge(reply, held * micro)
        assert measured and measured[0] == paid * micro
        spent += paid
        if slot < 7:
            continue  # 首轮和故障定位的费用计入总额，复核只取修正后六批
        lines = samples[slot - 7]
        view = _view(*lines)
        original = deepcopy(view)
        plans = dispatch.policy.prepare_context(view)
        assert len(plans) == 1 and plans[0]["lines"] == lines
        # 旧回执早于网关的多金额字段。沿用原评测的本地补足步骤。
        reply["items"] = [
            local_fields(item, lines[item["id"] - 1]) for item in reply["items"]
        ]
        notes = dispatch.policy.review_candidates(view, plans, [reply])
        assert view == original
        by_source = {tuple(n["ids"]): n for n in notes}
        assert len(by_source) == len(notes) == len(lines)
        for i, line in enumerate(lines, 1):
            note = by_source[(str(i),)]
            assert note["versions"] == [str(i)]
            assert note["summary"]["excerpt"] == line
            assert (line, note["kind"]) == SAMPLES[checked]
            checked += 1
    assert checked == len(SAMPLES) == 30
    assert 0 < spent <= LIMIT
    print(f"EW-H 核对 {len(rows)} 次调用，已计 {spent} 微元，复核 {checked} 组")
