"""手工执行的百件本地模型基准。只构造合成解析视图，不连接案件库。"""

from time import perf_counter

from caseaxis.directory import classify, partition


def material(i):
    key = str(i)
    body = [
        f"合成材料第{i}份，交易编号 DEMO{i:04d}。",
        f"双方约定于六月支付货款{i + 1000}元。",
        "对方表示尚未收到货款，需核实转账凭证。",
    ]
    units, passages = [], []
    for n, text in enumerate(body, 1):
        uid = f"{key}-{n}"
        units.append(
            {
                "id": uid,
                "kind": "TEXT",
                "location": {"type": "text", "line": n},
                "candidates": [],
                "review": {"revision": 1},
            }
        )
        part = {
            "id": uid,
            "start": 0,
            "end": len(text),
            "status": "OPEN",
            "eligible": False,
        }
        passages.append({"text": text, "parts": [part], "risks": ["待核"]})
    return {"units": units, "passages": passages}


def main():
    views = [material(i) for i in range(100)]
    start = perf_counter()
    groups = []
    for i, view in enumerate(views):
        items, skipped = partition(str(i), f"合成材料{i}.txt", view, set())
        assert not skipped
        groups.extend(items)
    split = perf_counter()
    result, versions = classify(groups)
    end = perf_counter()
    refs = [r["id"] for g in result for r in g["refs"]]
    assert sorted(refs) == sorted(u["id"] for v in views for u in v["units"])
    covered = sum(bool(g.get("model")) for g in result)
    print(
        f"files=100 refs={len(refs)} groups={len(result)} model={covered} "
        f"partition={split - start:.3f}s classify={end - split:.3f}s "
        f"total={end - start:.3f}s versions={versions}"
    )
    assert versions and covered == len(result), "模型未覆盖全部分组"


if __name__ == "__main__":
    main()
