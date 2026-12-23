"""Neo4j 本机 HTTP 事务。在同一批事务内建立、查询并删除无业务属性的图。"""

import base64
import json
import os
from collections import Counter, defaultdict
from http.client import HTTPConnection, HTTPException
from uuid import uuid4

LIMIT = 128
CREATE = """
UNWIND range(0, $size-1) AS i
CREATE (n:CaseAxisProjection {batch:$batch, idx:i})
WITH n ORDER BY n.idx
WITH collect(n) AS nodes
UNWIND $edges AS pair
WITH nodes[pair[0]] AS a, nodes[pair[1]] AS b, pair[2] AS idx
CREATE (a)-[r:CX_LINK {idx:idx}]->(b)
RETURN count(r)
"""
QUERY = """
MATCH (a:CaseAxisProjection {batch:$batch})-[x:CX_LINK]-(b)-[y:CX_LINK]-(c)
WHERE a <> c AND b.batch=$batch AND c.batch=$batch
  AND (($focus IS NULL AND a.idx<c.idx) OR a.idx=$focus)
RETURN x.idx, y.idx
LIMIT $limit
"""
CLEANUP = """
MATCH (n:CaseAxisProjection {batch:$batch}) DETACH DELETE n RETURN count(*)
"""


def _commit(statements):
    # HTTPConnection 固定回环、无重定向或系统代理，避免把材料或凭据转给其他地址。
    password = os.environ["CASEAXIS_NEO4J_PASSWORD"]
    port = int(os.environ["CASEAXIS_NEO4J_PORT"])
    if not password or not 1 <= port <= 65535:
        raise ValueError
    auth = base64.b64encode(("neo4j:" + password).encode()).decode("ascii")
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(
            "POST",
            "/db/neo4j/tx/commit",
            json.dumps({"statements": statements}),
            {
                "Content-Type": "application/json",
                "Authorization": "Basic " + auth,
                "max-execution-time": "4000",
            },
        )
        reply = conn.getresponse()
        if reply.status != 200:
            raise ValueError
        return json.loads(reply.read(65536))
    finally:
        conn.close()


def _expected(pairs, focus):
    # 按中间点的邻接数核对结果数，扣除折返同一端点的平行边。不能把漏查当成无路径。
    adjacent = defaultdict(Counter)
    for left, right, _ in pairs:
        adjacent[left][right] += 1
        adjacent[right][left] += 1
    count = 0
    for neighbors in adjacent.values():
        degree = sum(neighbors.values())
        if focus is None:
            count += sum(n * (degree - n) for n in neighbors.values()) // 2
        else:
            n = neighbors[focus]
            count += n * (degree - n)
    return min(LIMIT + 1, count)


def _query(nodes, edges, focus):
    batch = uuid4().hex
    # 只传数组下标和每次随机生成的批号，业务 ID 和文本留在当前进程。
    pairs = [[nodes[e["from"]], nodes[e["to"]], i] for i, e in enumerate(edges)]
    reply = _commit(
        [
            {
                "statement": CREATE,
                "parameters": {"batch": batch, "size": len(nodes), "edges": pairs},
            },
            {
                "statement": QUERY,
                "parameters": {"batch": batch, "focus": focus, "limit": LIMIT + 1},
            },
            {"statement": CLEANUP, "parameters": {"batch": batch}},
        ]
    )
    if reply["errors"] != []:
        raise ValueError
    created, found, removed = reply["results"]
    if created["data"][0]["row"] != [len(edges)] or removed["data"][0]["row"] != [len(nodes)]:
        raise ValueError
    paths = []
    seen = set()
    for row in found["data"]:
        x, y = row["row"]
        if not all(type(i) is int and 0 <= i < len(edges) for i in (x, y)):
            raise ValueError
        left, right = set(pairs[x][:2]), set(pairs[y][:2])
        if len(left & right) != 1 or (focus is not None and focus not in left - right):
            raise ValueError
        key = frozenset((x, y))
        if key in seen or len(paths) > LIMIT:
            raise ValueError
        seen.add(key)
        paths.append([edges[x]["id"], edges[y]["id"]])
    if len(paths) != _expected(pairs, focus):
        raise ValueError
    return paths


def paths(graph, focus):
    nodes = {node["id"]: i for i, node in enumerate(graph["nodes"])}
    edges = [e for e in graph["edges"] if e["state"] == "formal"]
    if not edges:
        return {"engine": "local", "paths": [], "warning": None}
    try:
        result = _query(nodes, edges, nodes[focus] if focus else None)
    except (OSError, HTTPException, KeyError, TypeError, ValueError, IndexError, AttributeError):
        return {
            "engine": "local",
            "paths": [],
            "warning": "图服务未配置或路径未能核验，仅展示本地直接关系。两跳路径未查，请稍后重试。",
        }
    return {
        "engine": "neo4j",
        "paths": result[:LIMIT],
        "warning": f"仅展示前 {LIMIT} 条路径，请选择节点缩小查询范围。"
        if len(result) > LIMIT
        else None,
    }
