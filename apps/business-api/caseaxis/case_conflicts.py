"""全案比对。模型只提供相近记录，律师决定单独按两个事实版本保存。"""

import re
import unicodedata
from decimal import Decimal

from . import conflict_progress, directory, semantic_input
from .intake_access import Transfer
from .operations import digest, fields, string
from .organization import check, enum, ids
from .protocol import Problem

TX = re.compile(r"(?:交易编号|流水号|交易号|合同编号|订单号)[：:\s]*([\w-]{3,40})", re.ASCII)
AMOUNT = re.compile(r"(?<![\d.负-])(\d+(?:\.\d+)?)\s*(万?)元")
DATE = re.compile(r"(?<!\d)(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})日?(?!\d)")
ROLE = re.compile(
    r"(付款人|收款人|借款人|出借人|担保人|原告|被告|甲方|乙方|户主|登记人|所有权人)"
    r"[:\s]*([\u3400-\u9fff·]{2,15})(?=[,，、。;；\s]|$)"
)
ACTION = re.compile(
    r"支付|转账|还款|借款|还清|到账|收款|收到|交付|签署|签订|离婚|结婚|分居|"
    r"共同生活|同居|出资|购房|转让|登记|抚养|探望|赠与|同意|承认|到场|归还|搬离|发生"
)
DENY = re.compile(r"尚未|没有|从未|未曾|并未|未向|并非|否认|拒绝|不曾|不承认|不同意|未[付收转还签交到登发分]")
ALTERNATIVES = (
    re.compile("现金|银行转账|微信转账|支付宝转账|支票"),
    re.compile("赠与|借款|投资款|还款|货款"),
    re.compile("共同出资|单独出资|全额出资"),
    re.compile("共同居住|分开居住|分居"),
)
PLAN = re.compile(r"约定|下周|承诺|计划|若|如果|拟于|将于|应当|应付|愿意|预计")
PAID = re.compile(r"已经|实际|已[付款收转还签交到登发分]|确认收到|履行完毕")
IGNORED = re.compile(r"[\d\s，。,:、；;./年月日元万「」（）()：\-]+")
KINDS = ("金额", "时间", "主体", "陈述", "履行情况", "事件经过")


def eligible(op):
    """只使用当前成员可完整核查的事实、命题、用途及有效正式引用。"""
    refs = {
        (r["id"], part["id"])
        for r in op.rows.values()
        if r["kind"] == "entry" and r["current"] and not r["impact"] and r["state"] == "已确认"
        for part in r["parts"]
    }
    rows = {}
    for r in op.rows.values():
        if r["kind"] != "fact" or not r["current"] or r["impact"] or r["state"] == "已驳回":
            continue
        p = op.rows.get(r["prop"])
        if not p or p["impact"] or not p["current"] or r["validity"] == "已被替代":
            continue
        uses = [op.rows.get(uid) for uid in r["uses"]]
        if not uses or any(
            not u or u["kind"] != "use" or u["prop"] != p["id"] or not u["current"] or u["impact"]
            or (u["entry"], u["ref"]) not in refs for u in uses
        ):
            continue
        if all("resolve_conflict" in op.rights[i] for i in r["items"]):
            rows[r["id"]] = r
    return rows


def single(values):
    return next(iter(values)) if len(values) == 1 else None


def features(row):
    text = unicodedata.normalize("NFKC", row["text"])
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$|,))", "", text)
    amount = Decimal(row["amount"]) if row["amount"] else single({
        Decimal(n) * (10000 if unit else 1) for n, unit in AMOUNT.findall(text)
    })
    dates = {tuple(map(int, d)) for d in DATE.findall(row["event"] + " " + text)}
    roles = {(k, v) for k, v in ROLE.findall(text) if not ACTION.search(v)}
    tokens = IGNORED.sub("", ROLE.sub("", TX.sub("", text)))
    return {
        "refs": row["refs"], "tx": set(TX.findall(text)), "amount": amount,
        "date": single(dates), "roles": roles, "subject": row["subject"],
        "actions": set(ACTION.findall(text)), "deny": bool(DENY.search(text)),
        "events": [single(set(pattern.findall(text))) for pattern in ALTERNATIVES],
        "plan": bool(PLAN.search(text)), "done": bool(PAID.search(text)),
        "grams": {tokens[i:i+2] for i in range(len(tokens) - 1)},
    }


def differences(a, b, similar):
    if a["refs"] == b["refs"] or (a["tx"] and b["tx"] and a["tx"].isdisjoint(b["tx"])):
        return [], ""
    transaction = bool(a["tx"] & b["tx"])
    same_actor = bool(a["roles"] & b["roles"] or a["subject"] and a["subject"] == b["subject"])
    different_event = any(x and y and x != y for x, y in zip(a["events"], b["events"], strict=True))
    same_action = bool(a["actions"] & b["actions"]) or different_event
    same_date = bool(a["date"] and a["date"] == b["date"])
    same_amount = a["amount"] is not None and a["amount"] == b["amount"]
    shared = len(a["grams"] & b["grams"])
    close = shared >= 4 and shared * 2 >= max(len(a["grams"]), len(b["grams"]))
    if transaction:
        basis = "同一编号"
    elif same_action and sum((same_actor, same_date, same_amount)) >= 2:
        basis = "行为与多项要素一致"
    elif close and (same_action or same_actor or same_amount or same_date):
        basis = "上下文相近"
    elif similar and (same_action or same_actor or shared >= 3):
        basis = "本地模型匹配相似陈述"
    else:
        return [], ""
    kinds = []
    if a["amount"] is not None and b["amount"] is not None and a["amount"] != b["amount"]:
        kinds.append("金额")
    if a["date"] and b["date"] and not same_date:
        kinds.append("时间")
    if (a["subject"] and b["subject"] and a["subject"] != b["subject"]) or any(
        k == j and v != w for k, v in a["roles"] for j, w in b["roles"]
    ):
        kinds.append("主体")
    if a["deny"] != b["deny"] and (same_action or similar or transaction):
        kinds.append("陈述")
    if (a["plan"] and b["done"] or b["plan"] and a["done"]) and a["plan"] != b["plan"]:
        kinds.append("履行情况")
    if different_event:
        kinds.append("事件经过")
    return kinds, basis


def compare(rows, report):
    total = len(rows)
    report("compare", 0, total)
    parsed = [features(row) for row in rows]
    links, model = {}, None
    if directory.ENGINE.acquire(blocking=False):
        try:
            links, model = semantic_input.mining_related(
                [r["text"][:1000] for r in rows], list(range(total)),
                lambda done: report("compare", done, total),
            )
        finally:
            directory.ENGINE.release()
    pairs = []
    count = total * (total - 1) // 2
    done = 0
    for i, a in enumerate(parsed):
        report("group", done, count)
        for j in range(i + 1, total):
            done += 1
            kinds, basis = differences(a, parsed[j], links.get(i) == j or links.get(j) == i)
            if kinds:
                pairs.append({
                    "facts": [rows[i]["id"], rows[j]["id"]], "kinds": kinds, "basis": basis,
                })
    pairs.sort(key=lambda pair: (pair["basis"] != "同一编号", -len(pair["kinds"])))
    report("verify", done, count)
    return {
        "pairs": pairs, "model": model, "count": total, "comparisons": done,
        "truncated": sum(len(r["text"]) > 1000 for r in rows) if model else 0,
    }


def snapshot(op, body):
    from .library import browse

    view = browse(op, None, {"view": "workspace"})
    if body["version"] != view["version"]:
        raise Problem(412)
    return {key: op.rows[key] for key in view["conflict_facts"]}


def conflict_status(op, key, body):
    fields(body, ["version"])
    facts = snapshot(op, body)
    if len(facts) < 2:
        return {"state": "idle"}
    for fact in facts.values():
        op.allowed(fact["items"], "resolve_conflict")
    return conflict_progress.status(op, facts, body["version"])


def check_case_conflicts(op, key, body, *, analysis=None):
    fields(body, ["version"], ["mode"])
    mode = enum(body.get("mode", "sync"), ["sync", "start", "recover"])
    facts = snapshot(op, body)
    check(len(facts) >= 2)
    for fact in facts.values():
        op.allowed(fact["items"], "resolve_conflict")
    if analysis is None:
        rows = []
        for fact in facts.values():
            p = op.rows[fact["prop"]]
            uses = [op.rows[uid] for uid in fact["uses"]]
            text = fact["statement"]
            # 生成时附加的分类前缀不能作为两件材料描述相同事件的证据。
            if "（原文）「" in text and text.endswith("」"):
                text = text.split("（原文）「", 1)[1][:-1]
            for u in uses:
                if u["quote"] not in text:
                    text += "\n" + u["quote"]
            rows.append({
                "id": fact["id"], "amount": fact["amount"], "text": text,
                "subject": p["subject"], "event": p["event"],
                "refs": {u["ref"] for u in uses},
            })

        keys = list(facts)

        def run(report):
            return keys, compare(rows, report)

        if mode != "sync":
            job = conflict_progress.begin(op, facts, body["version"], mode == "recover", run)
            if not isinstance(job, Transfer):
                op.meta["reused"] = True
            return job
        return Transfer(lambda: run(getattr(op.ctx.request.state, "directory_progress", lambda *_: None)))
    if isinstance(analysis, Problem):
        raise analysis
    previous, analysis = analysis
    if previous != list(facts):
        raise Problem(412)
    op.meta.update(model=analysis["model"], inputs=len(facts), pairs=len(analysis["pairs"]))
    if mode != "sync":
        op.meta.update(background=True, restored=mode == "recover")
    return analysis


def decide_case_conflict(op, key, body):
    fields(body, ["version", "facts", "kinds", "decision", "reason", "scope"])
    facts = snapshot(op, body)
    pair = sorted(ids(body["facts"]))
    check(len(pair) == 2 and all(i in facts for i in pair))
    left, right = [facts[i] for i in pair]
    items = left["items"] + right["items"]
    op.allowed(items, "resolve_conflict")
    uses = left["uses"] + right["uses"]
    check({op.rows[u]["ref"] for u in left["uses"]} != {op.rows[u]["ref"] for u in right["uses"]})
    token = digest(["case-conflict", *pair])
    old = next((r for r in op.rows.values() if r["kind"] == "issue" and r["current"]
                and r["issue_key"] == token), None)
    if old and old["impact"]:
        raise Problem(412)
    op.match(old["revision"] if old else 0)
    kinds = body["kinds"]
    check(isinstance(kinds, list) and 0 < len(kinds) <= len(KINDS) and all(k in KINDS for k in kinds))
    decision = enum(body["decision"], ["待核查", "仍存在争议", "已有解释", "排除冲突", "律师已处理"])
    payload = {
        "prop": left["prop"], "case_props": [left["prop"], right["prop"]],
        "case_pair": pair, "uses": uses, "issue_type": "事实", "question": "全案核查 · " + "、".join(kinds),
        "kinds": kinds, "issue_key": token, "risk": "普通", "subject": "", "event": "",
        "reason": string(body["reason"], 500), "scope": string(body["scope"], 500),
    }
    return op.save(
        "issue", decision, payload, items, pair + uses, prior=old,
        prop_id=left["prop"], issue_key=token,
    )
