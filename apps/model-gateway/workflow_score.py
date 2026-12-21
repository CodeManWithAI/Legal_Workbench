"""EW-H 离线计分。只读合成回执，不触发外部请求。"""

import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from time import perf_counter

from gateway.policy import FLASH, Refused
from gateway.semantic import local_fields
from gateway.workflow_samples import SAMPLES

# 第二轮前补录的工程观察点。不是盲评，“至今”等按原文字面保留。
TIME = {
    1: "下个月",
    2: "昨天",
    9: "至今",
    11: "下月十五号之前",
    12: "刚刚",
    15: "下周",
    16: "昨天",
    21: "周五",
    22: "上周五",
}
AMOUNTS = {7: ("五十万", "十万", "四十万"), 17: ("50万元", "45万元"), 27: ("十万元",)}
FIELDS = (("time", TIME), ("amount", AMOUNTS))


def rules_only(groups):
    """调用生产解析器的候选提取步骤，输入是相同的原文，无模拟返回值。"""
    parser = Path(__file__).resolve().parents[1] / "document-parser"
    sys.path.insert(0, str(parser))
    try:
        from protocol import Result
        from rules import annotate

        result = {}
        for i, text in enumerate((line for group in groups for line in group), 1):
            doc = Result()
            doc.emit("TEXT", text, {"type": "text", "line": 1})
            annotate(doc, "txt")
            result[i] = doc.units[0]["candidates"]
        return result
    finally:
        sys.path.pop(0)


def field_scores(fields, candidates):
    hits = misses = extras = 0
    missing = []
    for i in range(1, len(SAMPLES) + 1):
        expected = fields.get(i, ())
        gold = {expected} if isinstance(expected, str) else set(expected)
        values = candidates.get(i, set())
        hits += len(values & gold)
        misses += len(gold - values)
        extras += len(values - gold)
        if gold - values:
            missing.append(i)
    return {"hits": hits, "missed": misses, "extra": extras, "missing": missing}


def compare(groups, rules, receipts):
    correct = Counter()
    missed = Counter()
    mistaken = Counter()
    rejected = Counter()
    use = Counter()
    details = []
    extracts = {}
    for batch, lines in enumerate(groups):
        result = receipts.get(batch)
        if result is None:
            details.append((batch + 1, "未测"))
            continue
        if result["model"] != FLASH:
            raise Refused("MODEL_MISMATCH")
        use.update(result["usage"])
        rejected.update(r["reason"] for r in result.get("rejected", []))
        for item in result["items"]:
            n = item["id"]
            i = batch * 5 + n
            if type(n) is not int or not 1 <= n <= len(lines) or i in extracts:
                raise Refused("INVALID_REFERENCE")
            if not all(
                isinstance(item[k], str) and item[k] in lines[n - 1]
                for k in ("subject", "time", "amount", "action")
            ):
                raise Refused("INVALID_FIELD")
            extracts[i] = item
    # 对 30 个预标的闭集判断点计分，不把关键词识别当成完成语义分类。
    for i, (_, kind) in enumerate(SAMPLES, 1):
        actual = extracts.get(i, {}).get("type")
        if actual == kind:
            correct[kind] += 1
        else:
            missed[kind] += 1
            if actual:
                mistaken[actual] += 1
            details.append((i, kind, actual or "无有效建议"))
    scores = {}
    for k, fields in FIELDS:
        types = {"DATE", "RELATIVE_DATE"} if k == "time" else {"AMOUNT"}
        base = {n: {r["value"] for r in rows if r["kind"] in types} for n, rows in rules.items()}
        combined = {n: values.copy() for n, values in base.items()}
        for n, item in extracts.items():
            if item[k]:
                combined[n].add(item[k])
        # 首轮回执只展示原指标。补足版使用与业务网关相同的本地函数，禁止二次外发。
        enhanced = {n: values.copy() for n, values in combined.items()}
        if k == "amount":
            for n, item in extracts.items():
                merged = local_fields(item, SAMPLES[n - 1][0])
                enhanced[n].update(merged["amounts"])
        scores[k] = {
            "规则": field_scores(fields, base),
            "规则加模型": field_scores(fields, combined),
            "本地补足后": field_scores(fields, enhanced),
        }
    return {
        "有效建议": len(extracts),
        "正确": sum(correct.values()),
        "未命中": sum(missed.values()),
        "错分": sum(mistaken.values()),
        "未覆盖": len(SAMPLES) - len(extracts),
        "逐类正确": correct,
        "逐类漏提": missed,
        "逐类误报": mistaken,
        "承诺或有条件误作已付": sum(
            1
            for n, x in extracts.items()
            if SAMPLES[n - 1][1] in {"付款承诺", "条件付款", "还款意愿"} and x["type"] == "已付陈述"
        ),
        "拒绝": rejected,
        "未命中明细": details,
        "字段观察": scores,
        "引用字段可逐字定位": len(extracts),
        "用量": use,
        "元": str(sum(Decimal(r["cost"]) for r in receipts.values())),
        "时长毫秒": sum(r["elapsed_ms"] for r in receipts.values())
        if receipts and all("elapsed_ms" in r for r in receipts.values())
        else None,
    }


def report(path, groups):
    t = perf_counter()
    rules = rules_only(groups)
    print("既有规则提取", round((perf_counter() - t) * 1000, 1), "毫秒，含模块加载")
    print(
        "任一规则命中",
        sum(bool(v) for v in rules.values()),
        "/",
        len(rules),
        "类型",
        dict(Counter(c["kind"] for row in rules.values() for c in row)),
    )
    if not path.is_file():
        print("未提供本机合成回执，只复现规则组。")
        return
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT slot,held,paid,receipt FROM calls ORDER BY slot").fetchall()
    receipts = {}
    held = paid = 0
    for slot, reserved, cost, raw in rows:
        if cost is None or raw is None:
            held += reserved
            continue
        r = json.loads(raw)
        if not 0 <= cost <= reserved or Decimal(r["cost"]) * 1_000_000 != cost:
            raise Refused("INVALID_LEDGER")
        receipts[slot] = r
        paid += cost
    for label, start in (("首轮", 0), ("回归", 7)):
        output = compare(
            groups, rules, {i - start: r for i, r in receipts.items() if start <= i < start + 6}
        )
        if not start:
            for scores in output["字段观察"].values():
                scores.pop("本地补足后")
        print(label, json.dumps(output, ensure_ascii=False))
    if 6 in receipts:
        repro = receipts[6]
        print(
            "定位复测",
            repro["cost"],
            "元",
            repro.get("rejected", []),
            repro.get("elapsed_ms"),
            "毫秒",
        )
    print("全部已计", paid, "微元，待核预占", held, "微元")
