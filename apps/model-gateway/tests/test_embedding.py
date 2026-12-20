"""QA-07。常规运行不加载模型，显式指定 CASEAXIS_EMBEDDING_QA 执行离线真机验收。"""

import json
import math
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

import pytest

from gateway import embedding as bge

DOCUMENTS = [
    "转账凭证：2025年5月8日，陈某向周某银行账户转入人民币50000元，附言借款。",
    "借条：周某向陈某借款50000元，双方约定于2025年5月8日放款。",
    "转账凭证：2025年5月8日，周某向陈某银行账户转入人民币50000元，附言还款。",
    "微信记录：钱我收到了，还差你三万块，下个月一定还清。",
    "微信记录：三万块我已经全部还清了，咱们互不相欠。",
    "微信记录：我没收到你说的那笔钱，谈不上还款。",
    "催收函邮寄记录：6月1日信件已寄出，等待收件人签收。",
    "快递回执：6月3日，逾期还款催告函由周某本人签收。",
    "快递退件：催告函收件人地址有误，原件退回发件人。",
    "双方补充约定：原定四月底支付的尾款，现同意延至六月三十日付清。",
    "双方补充约定：尾款须按原定日期支付，卖方明确拒绝延期。",
    "双方补充约定：交货时间顺延两个月，付款日期不变。",
    "保证条款：保证人承担连带责任保证，保证期间为六个月。",
    "保证条款：保证方式为一般保证，期限六个月。",
    "证人说明：我仅作为见证人签字，没有为这笔借款提供担保。",
    "银行电子回单：转账申请已受理，最终入账结果以银行处理为准。",
    "交易明细：因账户信息错误，转出的款项已原路退回。",
    "银行电子回单：收款行确认入账，交易状态为成功。",
]
QUERIES = [
    ("哪份凭证显示陈某实际把五万元借款打给了周某？", 0),
    ("借款人在哪里承认还有欠款没还完？", 3),
    ("什么材料能证明催款通知已经送到债务人本人手中？", 7),
    ("哪条约定把最后一笔货款的支付期限往后推了？", 9),
    ("哪一条写明了连带责任保证？", 12),
    ("哪笔交易没有到账而且钱又退回来了？", 16),
]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempted = []

    def deny(*args, **kwargs):
        attempted.append(1)
        raise AssertionError("本地推理尝试建立网络连接")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    yield
    assert not attempted


@pytest.mark.parametrize("bad", [None, "", [], [" \t"], ["有效", ""], [1], [None]])
def test_invalid_input_never_loads_model(tmp_path, bad):
    engine = bge.EmbeddingEngine(directory=tmp_path)
    with pytest.raises(bge.EmbeddingError, match="INVALID_INPUT"):
        engine.embed(bad)
    assert not engine.status()["ready"]


def test_missing_and_wrong_weights_block(tmp_path):
    engine = bge.EmbeddingEngine(directory=tmp_path)
    with pytest.raises(bge.EmbeddingError, match="MODEL_MISSING"):
        engine.load()
    assert "pytorch_model.bin" in engine.status()["missing_files"]
    assert all(not os.path.isabs(name) for name in engine.status()["missing_files"])
    for line in bge.MANIFEST.read_text(encoding="utf8").splitlines():
        if not line.startswith("#"):
            path = tmp_path / line.split()[1]
            path.parent.mkdir(exist_ok=True)
            path.touch()
    with pytest.raises(bge.EmbeddingError, match="MODEL_UNVERIFIED"):
        engine.load()
    assert engine.status()["error"] == "MODEL_UNVERIFIED"
    assert not engine.status()["missing_files"]
    assert str(tmp_path) not in json.dumps(engine.status())


def test_concurrent_load_is_singleton(monkeypatch):
    calls = []
    engine = bge.get_engine()
    assert engine is bge.get_engine()

    def load():
        calls.append(1)
        engine._encoder = object()
        engine._device = "cpu"

    monkeypatch.setattr(engine, "_encoder", None)
    monkeypatch.setattr(engine, "_device", None)
    monkeypatch.setattr(engine, "_load", load)
    with ThreadPoolExecutor(max_workers=4) as executor:
        statuses = list(executor.map(lambda _: engine.load(), range(8)))
    assert len(calls) == 1 and all(s["ready"] for s in statuses)
    with pytest.raises(bge.EmbeddingError, match="MODEL_VERSION_CHANGED"):
        engine.embed(["测试"], expected_version="alternate-model")


class CharTokenizer:
    def num_special_tokens_to_add(self, **_):
        return 2

    def __call__(self, value, **kwargs):
        if kwargs.get("return_offsets_mapping"):
            return {"offset_mapping": [(n, n + 1) for n in range(len(value))]}
        return {"input_ids": list(range(len(value) + 2))}


def test_boundaries_are_complete_and_ordered():
    texts = ["第1段。第2段。第3段。", "六个字刚刚好", "甲乙，丙。丁戊己。"]
    segments = bge._segments(CharTokenizer(), texts, 8)
    for i, original in enumerate(texts):
        group = [seg for seg in segments if seg["source"] == i]
        assert "".join(original[s["start"] : s["end"]] for s in group) == original
        assert all(2 < s["tokens"] <= 8 for s in group)
    assert [s["end"] for s in segments if s["source"] == 0] == [4, 8, 12]
    assert len([s for s in segments if s["source"] == 1]) == 1


def test_no_silent_loss_of_split_information(monkeypatch):
    with pytest.raises(bge.EmbeddingError, match="UNSPLITTABLE_INPUT"):
        bge._segments(CharTokenizer(), ["合成测试"], 2)
    engine = bge.EmbeddingEngine()
    monkeypatch.setattr(engine, "embed", lambda texts: {"segments": [{}, {}]})
    with pytest.raises(bge.EmbeddingError, match="SEGMENT_MAP_REQUIRED"):
        engine.encode(["超长测试"])


def test_version_changed_while_encoding_never_returns_vectors(monkeypatch):
    class Encoder:
        tokenizer = CharTokenizer()

    engine = bge.EmbeddingEngine()
    engine._device = "cpu"
    engine._encoder = Encoder()
    engine._digest = "original"

    def changed(*args):
        engine._digest = "changed"
        return [[1.0]], [1]

    monkeypatch.setattr(engine, "_embed_segments", changed)
    with pytest.raises(bge.EmbeddingError, match="MODEL_VERSION_CHANGED"):
        engine.embed(["测试"], expected_version=engine.status()["version"])


def test_memory_pressure_reduces_batch_and_restarts_on_cpu(monkeypatch):
    import torch

    engine = bge.EmbeddingEngine()
    engine._device = "cuda"
    attempts = []

    def infer(pieces):
        attempts.append((engine._device, len(pieces)))
        if engine._device == "cuda":
            if len(attempts) == 2:
                return [[-1]] * len(pieces)
            raise torch.cuda.OutOfMemoryError()
        return [[1]] * len(pieces)

    def load_cpu():
        engine._device = "cpu"

    monkeypatch.setattr(engine, "_infer", infer)
    monkeypatch.setattr(engine, "load", load_cpu)
    texts = ["甲", "乙", "丙", "丁"]
    vectors, sizes = engine._embed_segments(texts, bge._segments(CharTokenizer(), texts, 8))
    assert attempts[:4] == [("cuda", 4), ("cuda", 2), ("cuda", 2), ("cuda", 1)]
    assert sizes == [1, 1, 1, 1] and vectors == [[1], [1], [1], [1]]
    assert engine.status()["fallback"] == "GPU_CAPACITY"


@pytest.mark.parametrize(
    "error,code", [(RuntimeError, "MODEL_LOAD_FAILED"), (MemoryError, "CPU_CAPACITY")]
)
def test_failed_loading_hides_details(monkeypatch, error, code):
    engine = bge.EmbeddingEngine()

    def unavailable():
        raise error("sensitive cause")

    monkeypatch.setattr(engine, "_load", unavailable)
    with pytest.raises(bge.EmbeddingError, match=code) as exc:
        engine.load()
    assert "sensitive" not in str(exc.value)


@pytest.mark.parametrize(
    "rows,width,value", [(1, 21, 0.1), (1, 1024, float("nan")), (1, 1024, 0.0), (2, 1024, 0.1)]
)
def test_invalid_output_is_never_published(rows, width, value):
    import torch

    class Batch(dict):
        def to(self, _device):
            return self

    class BadModel:
        def tokenizer(self, *args, **kwargs):
            return Batch(input_ids=torch.zeros((1, 8)))

        def model(self, *args, **kwargs):
            return {"dense_vecs": torch.full((rows, width), value)}

    engine = bge.EmbeddingEngine(device="cpu")
    engine._encoder = BadModel()
    engine._device = "cpu"
    with pytest.raises(bge.EmbeddingError, match="INVALID_EMBEDDING"):
        engine._infer(["测试"])


def test_explicit_gpu_check_cannot_report_cpu_success(monkeypatch):
    import torch

    engine = bge.EmbeddingEngine("cuda")
    engine._device = "cuda"

    def out_of_memory(*args):
        raise torch.cuda.OutOfMemoryError()

    monkeypatch.setattr(engine, "_infer", out_of_memory)
    with pytest.raises(bge.EmbeddingError, match="GPU_CAPACITY"):
        engine._embed_segments(["测试"], bge._segments(CharTokenizer(), ["测试"], 8))
    assert engine._device == "cuda"


def _cosine(query, document):
    return sum(a * b for a, b in zip(query, document, strict=True))


def _check_response(response):
    assert len(response["vectors"]) == len(response["segments"]) == response["usage"]["vectors"]
    assert all(
        len(vector) == 1024 and math.isclose(math.hypot(*vector), 1, abs_tol=1e-5)
        for vector in response["vectors"]
    )
    assert response["usage"]["cloud_cost"] == 0


DEVICE = os.getenv("CASEAXIS_EMBEDDING_QA")


@pytest.mark.skipif(DEVICE != "limited", reason="设置 CASEAXIS_EMBEDDING_QA=limited 运行限额验收")
def test_cuda_memory_limit_falls_back_to_cpu():
    """在独立测试进程内限制 PyTorch 分配额度，避免消耗其他进程的显存。"""
    import torch

    assert torch.cuda.is_available()
    capacity = torch.cuda.get_device_properties(0).total_memory
    limit = 128 * 1024 * 1024
    original = torch.cuda.get_per_process_memory_fraction()
    try:
        torch.cuda.set_per_process_memory_fraction(limit / capacity)
        engine = bge.EmbeddingEngine()
        result = engine.embed(DOCUMENTS[:1])
        _check_response(result)
        assert result["usage"]["fallback"] == "GPU_CAPACITY"
        assert result["usage"]["device"] == "cpu"
        assert result["usage"]["precision"] == "fp32"
        assert result["version"].endswith("/fp32")
        print(json.dumps({"cuda_limit_bytes": limit, "usage": result["usage"]}))
    finally:
        torch.cuda.set_per_process_memory_fraction(original)


@pytest.mark.skipif(
    DEVICE in (None, "limited"), reason="设置 CASEAXIS_EMBEDDING_QA=cpu 或 cuda 运行离线真机测试"
)
def test_local_bge(monkeypatch):
    assert DEVICE in ("cuda", "cpu")
    engine = bge.EmbeddingEngine(device=DEVICE)
    begin = perf_counter()
    state = engine.load()
    elapsed = perf_counter() - begin
    assert state["device"] == DEVICE
    assert state["precision"] == ("fp32" if DEVICE == "cpu" else "fp16")
    loaded = engine._encoder
    assert engine.load() == state and engine._encoder is loaded
    request = DOCUMENTS + [q for q, _ in QUERIES]
    result = engine.embed(request, expected_version=state["version"])
    _check_response(result)
    assert result["usage"]["batch_sizes"] == [8, 8, 8]
    assert [s["source"] for s in result["segments"]] == list(range(24))
    vectors = result["vectors"]
    (single,) = engine.encode(DOCUMENTS[:1])
    assert _cosine(single, vectors[0]) > 0.999
    correct_ranks = []
    first_hits = []
    for query, (_, target) in zip(vectors[len(DOCUMENTS) :], QUERIES, strict=True):
        ranks = sorted(range(len(DOCUMENTS)), key=lambda k: -_cosine(query, vectors[k]))
        correct_ranks.append(ranks.index(target) + 1)
        first_hits.append(ranks[0])
    print(
        json.dumps(
            {
                "cold_load_s": round(elapsed, 2),
                "ranks": correct_ranks,
                "hits": first_hits,
                "status": state,
                "usage": result["usage"],
            },
            sort_keys=True,
        )
    )
    assert max(correct_ranks) <= 3 and correct_ranks.count(1) >= 5
    with pytest.raises(bge.EmbeddingError, match="MODEL_VERSION_CHANGED"):
        engine.embed(DOCUMENTS[:1], expected_version="different")

    # 先用真实分词器确认 8192 边界，再执行分片推理。默认 CPU 使用缩小的测试窗口。
    long_text = DOCUMENTS[0] * 320
    slices = bge._segments(loaded.tokenizer, [long_text], bge.WINDOW)
    assert len(slices) > 1 and all(0 < s["tokens"] <= 8192 for s in slices)
    assert "".join(long_text[s["start"] : s["end"]] for s in slices) == long_text
    if DEVICE == "cpu" and os.getenv("CASEAXIS_FULL_WINDOW") != "1":
        monkeypatch.setattr(bge, "WINDOW", 96)
        long_text = DOCUMENTS[0] * 6
    result = engine.embed([long_text])
    _check_response(result)
    assert len(result["segments"]) > 1
    assert "".join(long_text[s["start"] : s["end"]] for s in result["segments"]) == long_text
    print(
        json.dumps({"split": [s["tokens"] for s in result["segments"]], "usage": result["usage"]})
    )
    assert engine._encoder is loaded
