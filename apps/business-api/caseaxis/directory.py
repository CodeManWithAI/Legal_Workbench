"""只读证据编排。离线模型在两次授权快照之间运行，不占用案件锁。"""

import re
from itertools import groupby
from threading import BoundedSemaphore
from time import monotonic

from . import parse_formats, parse_routes, semantic_input
from .continuity import TOPIC
from .intake_access import Transfer
from .operations import digest, fields
from .organization import check
from .protocol import Problem

ENGINE = BoundedSemaphore(1)
TOPICS = ["借款合同及借条", "转账及收款凭证", "还款承诺与催收", "对话及聊天记录", "交付与签收记录"]
HEADING = re.compile(
    r"^(借条|欠条|借款合同|收据|收条|转账凭证|银行回单|聊天记录|还款协议)(?:$|[：:\s])"
)


def snapshot(op):
    fields(op.body, ["scope", "items"])
    mode, ids = op.body["scope"], op.body["items"]
    check(mode in ("case", "selection", "single") and isinstance(ids, list))
    check(all(isinstance(i, str) for i in ids) and len(ids) == len(set(ids)))
    check((not ids) == (mode == "case") and (mode != "single" or len(ids) == 1))
    if not parse_formats.ready(op):
        raise Problem(404)
    allowed = [i for i in op.docs if "edit_split" in op.rights[i]]
    if not allowed or not set(ids).issubset(allowed):
        raise Problem(404)
    keys = ids or list(reversed(allowed))
    op.allowed(keys, "edit_split", ready=False)
    runs = {str(r.item_id): r for r in op.query(parse_routes.RUNS) if not r.superseded}
    protected = set()
    for row in op.rows.values():
        if row["current"] and not row["impact"]:
            if row["kind"] == "entry" and row["state"] == "已确认":
                protected.update(row["deps"])
            if row.get("topic") == "拆分" and row["state"] not in ("已确认", "暂不拆分"):
                protected.update(uid for g in row.get("groups", []) for uid in g["units"])
    files, groups, gaps = {}, [], []
    report = getattr(op.ctx.request.state, "directory_progress", None)
    for index, key in enumerate(keys):
        if report and index:
            report("verify", index, len(keys))
        doc, run = op.docs[key], runs.get(key)
        name = doc["original_name"]
        if doc["source_check"] != "CHECKED":
            gaps.append(name + " · 来源待核")
            continue
        if not run or run.state not in ("SUCCEEDED", "PARTIAL_SUCCESS"):
            gaps.append(name + " · 暂无可用解析")
            continue
        if str(run.file_version_id) != doc[
            "file_version_id"
        ] or run.source_revision != op.sources.get(key):
            gaps.append(name + " · 解析版本已变化")
            continue
        view = parse_routes.read_segments(op, run)
        files[key] = {
            "run_id": str(run.id),
            "file_version_id": doc["file_version_id"],
            "source_revision": run.source_revision,
            "revision": doc["revision"],
            "name": name,
        }
        if run.state == "PARTIAL_SUCCESS":
            gaps.append(name + " · 部分解析失败")
        pending = sum(
            x["severity"] != "INFO"
            and x["review"]["status"] not in ("ACCEPT", "REJECT", "RESOLVED")
            for x in view["issues"]
        )
        if pending:
            gaps.append(f"{name} · {pending} 个解析问题待核")
        sections, skipped = partition(key, name, view, protected)
        if skipped or not sections:
            gaps.append(
                f"{name} · 已编排或退回 {skipped} 处" if skipped else name + " · 无可用片段"
            )
        groups.extend(sections)
    return {"files": files, "groups": groups, "gaps": gaps}


def partition(key, name, view, protected):
    units = {u["id"]: u for u in view["units"]}
    groups, skipped, group = [], 0, None
    for passage in view["passages"]:
        for part in passage["parts"]:
            u = units[part["id"]]
            text = passage["text"][part["start"] : part["end"]]
            title = next(
                (
                    c["value"]
                    for c in u["candidates"]
                    if c["kind"] == "SPLIT" and isinstance(c["value"], str) and c["value"] in text
                ),
                "",
            )
            heading = HEADING.match(text.strip())
            if heading and u["kind"] not in ("MESSAGE", "TRANSCRIPT", "TRANSACTION"):
                title = title or heading[1]
            accepted = part.get("accepted_id")
            if part["status"] == "REJECT" or accepted in protected or part["id"] in protected:
                skipped += 1
                group = None
                continue
            transition = bool(group and part is passage["parts"][0] and TOPIC.match(text.strip()))
            if title or transition:
                group = None
            if group is None:
                category = {
                    "MESSAGE": "聊天记录",
                    "TRANSCRIPT": "视听资料",
                    "TRANSACTION": "交易记录",
                }.get(u["kind"], "书证")
                group = {
                    "title": (title or (text.strip()[:40] if transition else name))[:160],
                    "category": category,
                    "refs": [],
                    "basis": [
                        "原文标题分组"
                        if title
                        else "原文转入另一事项，请核对"
                        if transition
                        else "按文件与原文顺序"
                    ],
                }
                groups.append(group)
            group["refs"].append(
                {
                    "item": key,
                    "id": u["id"],
                    "revision": u["review"]["revision"],
                    "location": u["location"],
                    "text": text,
                    "_passage_start": passage["parts"][0]["id"],
                    "included": accepted if part.get("included") else None,
                    "eligible": bool(part["eligible"]),
                    "risks": passage["risks"],
                }
            )
    return groups, skipped


def classify(groups, report=None):
    """模型只比较授权文本与主题、同批材料。保留全部引用，未比较的范围明确标出。"""
    texts = ["\n".join(r["text"] for r in g["refs"]).strip() for g in groups]
    versions = set()
    if texts and ENGINE.acquire(blocking=False):
        try:
            deadline = monotonic() + 32
            for start in range(0, len(texts), 120):
                if monotonic() >= deadline:
                    break
                window = [t[:1000] or "空白" for t in texts[start : start + 120]]
                if report:
                    report("compare", start, len(texts))
                links, version = semantic_input.related(window + TOPICS)
                if not version:
                    break
                versions.add(version)
                for i in range(len(window)):
                    g = groups[start + i]
                    j = links.get(i)
                    g["model"] = True
                    if j is not None and j >= len(window):
                        g["tags"] = TOPICS[j - len(window)]
                        g["basis"].append("BGE-M3 相近主题，待核对")
                        if g["tags"] == "对话及聊天记录" and g["category"] == "书证":
                            g["category"] = "聊天记录"
                    elif j is not None:
                        g["basis"].append(
                            "BGE-M3 相似材料 · " + groups[start + j]["title"] + "（不等同于同源）"
                        )
        finally:
            ENGINE.release()
    if report:
        report("group", 0, len(groups))
    result, seen = [], {}
    for g, text in zip(groups, texts, strict=True):
        clean = "".join(text.split())
        if clean and clean in seen:
            g["basis"].append("疑似重复 · " + seen[clean] + "，保留两份核对")
        elif clean:
            seen[clean] = g["title"]
            if chat(g):
                matches = [
                    (old, overlap(old, g) or -overlap(g, old)) for old in result if chat(old)
                ]
                matches = [(old, n) for old, n in matches if n]
                if len(matches) == 1:
                    old, n = matches[0]
                    old["refs"] = old["refs"] + g["refs"] if n > 0 else g["refs"] + old["refs"]
                    old["basis"].append(f"聊天首尾重叠 {abs(n)} 字，保留原件，请核对顺序与身份")
                    old["model"] = old.get("model", False) and g.get("model", False)
                    continue
        result.append(g)
    for g in result:
        text = "\n".join(r["text"] for r in g["refs"]).strip()
        # 摘要按阅读段选取，避免只摘到后一处“支付”而遗漏前面的“未”。
        excerpts = (
            "".join(p["text"] for p in parts)
            for _, parts in groupby(
                g["refs"], key=lambda ref: ref.get("_passage_start", ref.get("id"))
            )
        )
        highlight = next(
            (
                s
                for s in excerpts
                if re.search("未收|没有|尚未|如果|转述|借款|还款|偿还|转账|支付|收款", s)
            ),
            text,
        )
        g["summary"] = highlight[:299] + ("…" if len(highlight) > 299 else "")
        for ref in g["refs"]:
            ref.pop("_passage_start", None)
        g["purpose"] = "待核实该材料所载内容及形成背景"
        if re.search("还款|偿还|支付|转账|款项", text):
            g["purpose"] = "核对原话涉及的款项、条件及履行情况，区分承诺与实际支付"
        elif "借" in text:
            g["purpose"] = "核对借款约定、参与人及交付依据"
        if not g.get("tags"):
            g["tags"] = "、".join(t for t in ["借款", "还款", "转账", "收款", "签收"] if t in text)
        if g["category"] in ("聊天记录", "视听资料", "交易记录") and g["tags"]:
            g["title"] = (g["category"] + " · " + g["tags"] + " · " + g["title"])[:160]
        g.setdefault("model", False)
    return result, sorted(versions)


def chat(g):
    return g["category"] == "聊天记录" or re.search("聊天|微信", g["title"])


def overlap(a, b):
    if {r["item"] for r in a["refs"]} & {r["item"] for r in b["refs"]}:
        return 0
    x, y = ["".join("".join(r["text"] for r in g["refs"]).split()) for g in (a, b)]
    return next(
        (
            n
            for n in range(min(len(x) - 1, len(y) - 1, 300), 11, -1)
            if x[-n:] == y[:n] and len(set(y[:n])) >= 6
        ),
        0,
    )


def plan(op, data):
    state = snapshot(op)
    fingerprint = digest(state)
    if data is None:
        def generate():
            report = getattr(op.ctx.request.state, "directory_progress", None) if op else None
            result = classify(state["groups"], report)
            if report:
                report("verify")
            return fingerprint, result

        return Transfer(generate)
    if isinstance(data, Problem):
        raise data
    previous, (groups, versions) = data
    if previous != fingerprint:
        raise Problem(412)
    op.meta.update(groups=len(groups), local_model=bool(versions), gaps=len(state["gaps"]))
    return {"files": state["files"], "gaps": state["gaps"], "groups": groups, "versions": versions}
