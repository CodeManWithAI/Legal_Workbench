"""独立运行的合成编码与检索基准。不访问案件数据，不替代业务库增量索引测试。"""

from hashlib import sha256
from math import ceil
from time import perf_counter
from uuid import uuid4

from caseaxis.retrieval_rank import rank, terms
from caseaxis.retrieval_vector import Store, embed


def sample(number):
    docs = {
        "note": "借条约定出借本金50万元，分两次转入账户。",
        "receipt": "银行回单显示对方已收到450000元。",
        "chat": "对方回复尚有余款未交。",
    }
    for i in range(97):
        docs[f"misc{i}"] = (
            f"第{number}批第{i}页，排期通知，拟于下月召开项目协调会议，参加人员名单另附。"
        )
    return docs


def main():
    name = "caseaxis_test_" + uuid4().hex
    store = Store(name)
    store.ensure()
    try:
        times = []
        for batch in range(6):
            docs = sample(batch)
            start = perf_counter()
            index = {}
            keys = list(docs)
            for n in range(0, len(keys), 24):
                part = keys[n : n + 24]
                model, vectors = embed([docs[key] for key in part])
                ids = [sha256(f"{batch}/{key}".encode()).hexdigest() for key in part]
                store.put(ids, vectors)
                index.update(
                    {
                        vid: (key, terms(docs[key]), model)
                        for key, vid in zip(part, ids, strict=True)
                    }
                )
            assert store.existing(list(index)) == set(index)
            times.append(round(perf_counter() - start, 3))
            print(f"batch={batch} seconds={times[-1]}", flush=True)
        print(
            "warm_p95=",
            sorted(times[1:])[ceil(0.95 * 5) - 1],
            "precision=",
            model.split("/")[-1],
        )
        result = rank("借款是否实际交付", docs, index, name)
        assert set(result["paths"].values()) == {"有命中"}
        top = {row["id"] for row in result["rows"][:20]}
        expected = {"note", "receipt", "chat"}
        print(
            f"synthetic_expected_found={len(top & expected)}/3 elapsed_ms={result['elapsed_ms']}"
        )
        empty = rank("海上保险承保范围", docs, index, name)
        print("unrelated_hits=", len(empty["rows"]), empty["paths"])
    finally:
        store.call("collections/drop")


if __name__ == "__main__":
    main()
