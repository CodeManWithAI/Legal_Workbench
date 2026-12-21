"""本地 BGE 只返回输入数组内的相似下标。子进程隔离模型依赖及网络。"""

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gateway.embedding import get_engine
from gateway.local_parsing import offline


def related(texts, anchors=0):
    if (
        not isinstance(texts, list)
        or type(anchors) is not int
        or not 0 <= anchors < len(texts)
        or not 2 <= len(texts) <= 128
        or not all(isinstance(t, str) and t.strip() and len(t) <= 1000 for t in texts)
    ):
        raise ValueError()
    result = get_engine().embed(texts)
    if {s["source"] for s in result["segments"]} != set(range(len(texts))):
        raise ValueError()
    links = []
    for left, vec in zip(result["segments"], result["vectors"], strict=True):
        scores = {}
        for right, candidate in zip(result["segments"], result["vectors"], strict=True):
            i, j = left["source"], right["source"]
            if i == j or (anchors and (i >= len(texts) - anchors or j < len(texts) - anchors)):
                continue
            score = sum(a * b for a, b in zip(vec, candidate, strict=True))
            if not math.isfinite(score):
                raise ValueError()
            if score >= 0.65:
                scores[j] = max(score, scores.get(j, 0))
        if scores:
            links.append([left["source"], max(scores, key=scores.get)])
    return {"links": links, "version": result["version"], "usage": result["usage"]}


if __name__ == "__main__":
    sys.addaudithook(offline)
    try:
        data = json.loads(sys.stdin.buffer.read(600000))
        if isinstance(data, dict):
            print(json.dumps(related(data["texts"], data["anchors"])))
        else:
            print(json.dumps(related(data)))
    except Exception:  # noqa: BLE001  子进程错误不向外暴露正文或配置
        sys.exit(1)
