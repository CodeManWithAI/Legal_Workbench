"""按当前权限从正式片段和事实账本投影关系。图服务仅接触匿名拓扑。"""

from . import evidence_graph_store, retrieval
from .intake_access import Transfer
from .operations import digest, fields
from .organization import check
from .protocol import Problem
from .retrieval_rank import NEGATIVE
from .retrieval_rank import fields as extract
from .retrieval_scope import scope
from .semantic_input import ENTITY, PERSON

MAX_UNITS = 200
MAX_TERMS = 8
MAX_USES = 300


def confirmed(records, selected):
    """所有依据都必须在本次投影内，不能只展示有利的一面。"""
    for key in sorted(records):
        fact = records[key]
        if fact["kind"] != "fact" or not fact["premise"]:
            continue
        refs = []
        for use_id in fact["uses"]:
            use = records.get(use_id)
            if not use or use["state"] != "已核验" or not use["current"] or use["impact"]:
                break
            entry = records.get(use["entry"])
            if not entry or not entry["current"] or entry["impact"] or entry["state"] != "已确认":
                break
            uid = next((p["unit_id"] for p in entry["parts"] if p["id"] == use["ref"]), None)
            if uid not in selected or uid not in use["deps"]:
                break
            refs.append((uid, use["direction"]))
        else:
            if refs:
                yield fact, refs


def build(op, rows=None, *, unit_limit=MAX_UNITS):
    """图谱视图限制展示量。挖掘可在同一授权范围内使用全部正式片段。"""
    if rows is None:
        rows = scope(op, False)
    chosen = sorted(rows, key=lambda k: (str(rows[k].item), k))[:unit_limit]
    nodes, edges, events = {}, {}, {}
    sources = [retrieval.describe(op, rows[key]) for key in chosen]
    partial = False

    def node(kind, identity, label):
        key = digest([str(op.cid), kind, identity])
        nodes[key] = {"id": key, "kind": kind, "label": label}
        return key

    def link(left, right, label, refs, state="formal"):
        key = digest([left, right, label, refs, state])
        edges[key] = {
            "id": key,
            "from": left,
            "to": right,
            "label": label,
            "sources": refs,
            "state": state,
        }

    # 名称或金额仅为字面索引。跨件相同只提示核查，不断言同人、同笔或来源独立。
    first = {}
    for src in sources:
        uid, quote = src["id"], src["quote"]
        material = node("material", src["item_id"], src["name"])
        amounts, dates, topics = extract(quote)
        title = "、".join(sorted(topics)) or "原文"
        if NEGATIVE.search(quote):
            title += "（含否定或争议表述）"
        if len(dates) == 1:
            title += " · " + next(iter(dates)).isoformat()
        event = node("event", uid, title + " · " + quote[:36])
        events[uid] = event
        link(material, event, "已纳入片段", [uid])
        people = sorted({m[m.lastindex] for expr in (ENTITY, PERSON) for m in expr.finditer(quote)})
        sums = [
            format(n.normalize(), "f") + " 元"
            for n in sorted(amounts)
            if n.adjusted() < 20 and n.as_tuple().exponent >= -8
        ]
        partial |= len(people) > MAX_TERMS or len(amounts) > MAX_TERMS or len(sums) < len(amounts)
        for kind, values, match in (("person", people, "同名"), ("amount", sums, "同额")):
            for value in values[:MAX_TERMS]:
                term = node(kind, value, value)
                link(event, term, "提及称谓" if kind == "person" else "记载金额", [uid])
                prior = first.setdefault(term, src)
                if prior["item_id"] != src["item_id"]:
                    label = match + "待核"
                    if op.docs[prior["item_id"]]["sha256"] == op.docs[src["item_id"]]["sha256"]:
                        label += "（同文副本）"
                    link(events[prior["id"]], event, label, [prior["id"], uid], "candidate")

    used = 0
    for fact, refs in confirmed(op.rows, events):
        if used + len(refs) > MAX_USES:
            partial = True
            break
        target = node("fact", fact["id"], fact["statement"])
        for uid, direction in refs:
            link(
                events[uid],
                target,
                "律师确认事实 · " + direction,
                [uid],
                "candidate" if direction == "待核" else "formal",
            )
        used += len(refs)

    graph = {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "sources": sources,
        "eligible": len(rows),
        "omitted": len(rows) - len(chosen),
        "partial": partial,
    }
    graph["version"] = digest([str(op.cid), str(op.viewer), sorted(rows), graph])
    return graph


def trace(graph, focus=None):
    """仅在释放业务事务后调用，图结果不替代本案授权。"""
    return evidence_graph_store.paths(graph, focus)


def evidence_graph(op, key, b, analysis=None):
    fields(b, [], ["version", "focus"])
    if b:
        check(set(b) == {"version", "focus"} and all(isinstance(v, str) for v in b.values()))
    graph = build(op)
    version = graph["version"]
    if b and b["version"] != version:
        raise Problem(412)
    focus = b.get("focus")
    if b and not any(n["id"] == focus for n in graph["nodes"]):
        raise Problem(404)
    if analysis is None:
        return Transfer(lambda: (version, trace(graph, focus)))
    if isinstance(analysis, Problem):
        raise analysis
    prior, result = analysis
    if prior != version:
        raise Problem(412)
    if graph["partial"] or graph["omitted"]:
        result["warning"] = (result["warning"] or "") + "本次达到图谱展示上限，未覆盖全部关系。"
    op.meta.update(engine=result["engine"], version=version, paths=len(result["paths"]))
    return graph | result
