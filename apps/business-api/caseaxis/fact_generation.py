"""从正式条目生成工作底稿候选。模型只辅助分类，证据及决定均由业务服务核对。"""

import re
from decimal import Decimal
from time import monotonic

from . import directory, ledger, parse_routes, semantic_input
from .access import manage
from .intake_access import Transfer
from .library import reference
from .operations import digest, fields, string
from .organization import check
from .protocol import Problem

DATE = re.compile(
    r"\d{4}(?:年\d{1,2}月\d{1,2}日|[-/]\d{1,2}[-/]\d{1,2})|下周|上周|今天|明天|昨天|下个月|上个月"
)
PERSON = re.compile(
    r"(?:借款人|出借人|收款人|付款人|甲方|乙方|发言人)[：:\s]*([\u3400-\u9fff]{2,20})(?=[，,。；、\s]|$)"
)
MONEY = re.compile(r"(?<![\d.,，\-负])(\d{1,14}(?:\.\d{1,2})?)\s*(万?)元")
TX = re.compile(r"(?:交易编号|流水号)[：:\s]*([A-Za-z0-9_-]{3,40})(?![A-Za-z0-9_-])")


def describe(text):
    if re.search("转述|听说|据称|据说|告诉我|他说|她说", text):
        return "转述", "原始陈述能否核实？", "需补查原始来源"
    if re.search("如果|只有|除非|只要|等到|条件|若(?!干)|才支付|方可", text):
        return "附条件陈述", "所述条件及履行情况能否核实？", "需核对条件是否满足"
    if re.search(
        "没|并非|并未|未曾|尚未|从未|未支付|未付|未收|未转|未还|否认|不欠|不还|不承认|不支付|不付款",
        text,
    ):
        return "否定陈述", "原文否认了什么，是否存在相反材料？", "需对照完整上下文"
    if re.search("承诺|下周|明天|应当|将于|约定|愿意|保证|下个月|会还", text):
        return "约定或承诺", "是否作出这项约定或承诺？", "不能据此认定已履行"
    if re.search("还款|转账|支付|收款|付款|到账|还清|归还", text):
        return "款项记载", "款项用途和实际履行情况能否核实？", "需核对付款与到账记录"
    return "材料记载", "该项记载能否得到其他材料印证？", "需补充独立依据"


def reading_index(op, run_id):
    """只取分段的核定版本顺序。未纳入的原文不带入候选。"""
    run = parse_routes.current(op, run_id)
    result = {}
    for passage in parse_routes.read_segments(op, run)["passages"]:
        expected = tuple(
            p.get("accepted_id") if p.get("included") and not p.get("blocked") else None
            for p in passage["parts"]
        )
        for uid in expected:
            if uid:
                result[uid] = expected
    return result


def contexts(entry, used, index):
    """只合并同一条目内按原序完整覆盖的阅读段落。残句单列待核。"""
    parts = entry["parts"]
    pos = 0
    while pos < len(parts):
        first = parts[pos]
        pos += 1
        if first["id"] in used:
            continue
        uid = first["unit_id"]
        run = first.get("run_id")
        expected = index(run).get(uid) if run else (uid,)
        span = [first]
        missing = True
        if expected and expected[0] == uid:
            selected = parts[pos - 1 : pos - 1 + len(expected)]
            if tuple(p["unit_id"] for p in selected) == expected and all(
                p["id"] not in used
                and p.get("run_id") == run
                and p["item_id"] == first["item_id"]
                and p["file_version_id"] == first["file_version_id"]
                and not p.get("gap")
                and not p.get("overlap")
                for p in selected
            ):
                span = selected
                pos += len(span) - 1
                missing = False
        yield (
            entry["id"],
            entry["title"],
            [p["id"] for p in span],
            "".join(p["quote"] for p in span),
            missing,
        )


def selection(op):
    used = {r["ref"] for r in op.rows.values() if r["kind"] == "use"}
    fresh, covered = [], 0
    indexes = {}

    def index(run):
        if run not in indexes:
            indexes[run] = reading_index(op, run)
        return indexes[run]

    for entry in op.rows.values():
        if (
            entry["kind"] != "entry"
            or not entry["current"]
            or entry["impact"]
            or entry["state"] != "已确认"
        ):
            continue
        if not all("verify_fact" in op.rights[i] for i in entry["items"]):
            continue
        op.allowed(entry["items"], "verify_fact")
        covered += sum(part["id"] in used for part in entry["parts"])
        fresh.extend(contexts(entry, used, index))
    if not op.used:
        raise Problem(409, "STATE_CONFLICT")
    return fresh, covered


TOPICS = [
    "借款合同与借据",
    "转账与付款凭证",
    "还款承诺与期限",
    "收款及款项用途",
    "催收通知",
    "交付与签收",
    "履行条件",
    "转述与证人陈述",
]


def classify(groups):
    for g in groups:
        g.update(method="RULE", topic="")
    if not groups or not directory.ENGINE.acquire(blocking=False):
        return
    try:
        start_time = monotonic()
        for first in range(0, len(groups), 120):
            if monotonic() - start_time > 32:
                break
            batch = groups[first : first + 120]
            links, version = semantic_input.related(
                [g["text"][:1000] for g in batch] + TOPICS, anchors=len(TOPICS)
            )
            if not version:
                break
            for i, g in enumerate(batch):
                g["model_version"] = version
                index = links.get(i, -1) - len(batch)
                if 0 <= index < len(TOPICS):
                    g.update(method="BGE_M3", topic=TOPICS[index])
    finally:
        directory.ENGINE.release()


def analyze(rows):
    # 先查完整语义，再限制展示长度。已确定的结构边界不因分类相同而消失。
    groups = []
    for entry, title, refs, quote, missing in rows:
        text = quote.strip()
        if missing:
            label, question, gap = "上下文待核", "原话是否完整？", "请补核相邻依据、顺序和原文范围"
        else:
            label, question, gap = describe(text)
        source = "" if missing else text
        dates = DATE.findall(source)
        names = PERSON.findall(source)
        txs = TX.findall(source)
        amounts = MONEY.findall(source)
        amount = ""
        if len(amounts) == 1:
            n, unit = amounts[0]
            amount = format(Decimal(n) * (10000 if unit else 1), "f")
        tx = txs[0] if len(txs) == 1 else ""
        event = dates[0] if len(dates) == 1 else ""
        subject = (
            names[0]
            if len(names) == 1 and not re.search("已经|支付|未|收到|还款|转账|承诺", names[0])
            else ""
        )
        key = (entry, label, tx, event, subject, amount)
        groups.append(
            {
                "key": key,
                "refs": refs,
                "title": title,
                "question": question,
                "gap": gap,
                "text": text,
            }
        )
    # 只向离线引擎提供授权原文。主题及相似度不可改变原文含义、金额或方向。
    classify(groups)
    by_tx = {}
    for g in groups:
        _, _, tx, _, _, amount = g["key"]
        if tx and amount:
            by_tx.setdefault(tx, set()).add(Decimal(amount))
    for g in groups:
        _, label, tx, event, subject, amount = g["key"]
        if g["topic"] and label == "材料记载":
            g["question"] = f"该记载与{g['topic']}有何关系？"
        if tx and len(by_tx.get(tx, ())) > 1:
            g["gap"] = f"交易编号 {tx} 有不同金额，核对是否为同一交易、同一口径"
        excerpt = g["text"]
        if len(excerpt) > 900:
            excerpt = excerpt[:899] + "…"
            g["gap"] += "；仅摘录开头，请回查全文"
        g["statement"] = f"{label}（原文）「{excerpt}」"
        g["question"] = f"{g['title']} · {label} · {g['question']}"
        g["subject"], g["event"], g["amount"] = subject, event, amount
    return groups


def create(op, g):
    rec, first = reference(op, g["refs"][0])
    check(rec["state"] == "已确认")
    op.allowed(rec["items"], "verify_fact")
    question = string(g["question"], 500)
    payload = {
        "question": question,
        "ref": first["id"],
        "subject": g.get("subject", ""),
        "event": g.get("event", ""),
        "direction": "正向",
        "purpose": "仅支持原文有此记载，实际经过待核"
        if g["method"] != "MANUAL"
        else "待核对原文与事实的关系",
    }
    prop = ledger.propose(
        op,
        None,
        payload,
        origin={"method": g["method"], "gap": g.get("gap", ""), "topic": g.get("topic", "")},
    )
    selected = [{"id": prop["use"], "items": rec["items"]}]
    for rid in g["refs"][1:]:
        entry, part = reference(op, rid)
        check(entry["id"] == rec["id"])
        use = ledger.add_basis(op, prop["id"], rec["items"], payload, entry, part)
        selected.append({"id": use["id"], "items": rec["items"]})
    ledger.store_fact(
        op, {"id": prop["id"], "items": rec["items"]}, g, "候选", selected, origin=g["method"]
    )
    return prop["id"]


def manual_fact(op, key, b):
    manage(op.case)
    fields(b, ["question", "statement", "ref"], ["amount", "event", "subject"])
    return {"id": create(op, {**b, "method": "MANUAL", "refs": [b["ref"]]})}


def generate_facts(op, key, b, analysis=None):
    manage(op.case)
    fields(b, [])
    rows, covered = selection(op)
    fingerprint = digest(rows)
    if analysis is None:
        return Transfer(lambda: (fingerprint, analyze(rows)))
    if isinstance(analysis, Problem):
        raise analysis
    previous, groups = analysis
    if previous != fingerprint:
        raise Problem(412)
    created = [create(op, g) for g in groups]
    count = sum(g["method"] == "BGE_M3" for g in groups)
    op.meta.update(generated=len(created), model_groups=count, covered=covered)
    return {
        "id": created[0] if created else "",
        "generated": len(created),
        "model_groups": count,
        "evaluated": sum("model_version" in g for g in groups),
        "covered": covered,
    }
