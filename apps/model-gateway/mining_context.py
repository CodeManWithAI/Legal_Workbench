"""同一次本案挖掘复用一个离线模型。只返回跨材料的相似块下标。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gateway.embedding import DIMENSION, get_engine
from gateway.local_parsing import offline

BATCH = 128


def related(texts, groups):
    import numpy as np

    if (
        not isinstance(texts, list)
        or not isinstance(groups, list)
        or len(texts) != len(groups)
        or not all(type(g) is int and 0 <= g < len(texts) for g in groups)
        or len(set(groups)) < 2
        or not all(isinstance(t, str) and t.strip() and len(t) <= 1000 for t in texts)
    ):
        raise ValueError("INVALID_INPUT")
    engine = get_engine()
    version = None
    vectors = np.empty((len(texts), DIMENSION), dtype=np.float32)
    for start in range(0, len(texts), BATCH):
        batch = texts[start : start + BATCH]
        result = engine.embed(batch, expected_version=version)
        if not result["version"] or (version and result["version"] != version):
            raise ValueError("MODEL_VERSION_CHANGED")
        version = result["version"]
        block = np.asarray(result["vectors"], dtype=np.float32)
        if (
            [s["source"] for s in result["segments"]] != list(range(len(batch)))
            or block.shape != (len(batch), DIMENSION)
            or not np.isfinite(block).all()
        ):
            raise ValueError("INVALID_EMBEDDING")
        vectors[start : start + len(batch)] = block

    # 编码批次不限制邻居范围。分块计算，避免常驻 N×N 相似度矩阵。
    items = np.asarray(groups)
    links = []
    for start in range(0, len(texts), BATCH):
        stop = start + BATCH
        scores = vectors[start:stop] @ vectors.T
        scores[items[start:stop, None] == items[None, :]] = -np.inf
        for offset, best in enumerate(scores.argmax(axis=1)):
            if scores[offset, best] >= 0.65:
                links.append([start + offset, int(best)])
    return {"links": links, "version": version, "count": len(texts)}


if __name__ == "__main__":
    sys.addaudithook(offline)
    try:
        data = json.load(sys.stdin.buffer)
        print(json.dumps(related(data["texts"], data["groups"])))
    except Exception:  # noqa: BLE001  不向业务进程或日志输出输入正文
        sys.exit(1)
