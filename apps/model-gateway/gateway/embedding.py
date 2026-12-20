"""网关进程内的 BGE-M3 稠密向量推理。只接收网关预先核准的文本。"""

from __future__ import annotations

import hashlib
import os
import threading
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

MODEL_DIR = Path(__file__).resolve().parents[3] / ".local" / "models" / "bge-m3"
MANIFEST = Path(__file__).with_name("bge-m3.sha256")
WINDOW = 8192
DIMENSION = 1024
BATCH_LIMIT = 8
_BREAKS = "。！？；\n!?;"


class EmbeddingError(RuntimeError):
    """只传播可公开的故障类别，禁止回显输入、路径和底层报错。"""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _manifest() -> dict[str, str]:
    entries = {}
    for line in MANIFEST.read_text(encoding="utf8").splitlines():
        if line and not line.startswith("#"):
            digest, name = line.split()
            entries[name] = digest
    return entries


def missing_files(directory: Path = MODEL_DIR) -> list[str]:
    """供本地诊断使用，只列清单中缺失的相对文件名，不加载模型。"""
    return [name for name in _manifest() if not (directory / name).is_file()]


def _verify(directory: Path) -> str:
    entries = _manifest()
    if not entries or any(not (directory / name).is_file() for name in entries):
        raise EmbeddingError("MODEL_MISSING")
    # 禁止额外的 adapter、分词配置或优先于 .bin 的权重改变实际加载的版本。
    allowed = set(entries) | {"1_Pooling", "README.md", ".cache", ".gitattributes"}
    for path in (*directory.iterdir(), *(directory / "1_Pooling").iterdir()):
        if (
            path.relative_to(directory).as_posix() not in allowed
            or path.is_symlink()
            or path.is_junction()
        ):
            raise EmbeddingError("MODEL_UNVERIFIED")
    for name, expected in entries.items():
        with (directory / name).open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                raise EmbeddingError("MODEL_UNVERIFIED")
    manifest = "\n".join(f"{k}={v}" for k, v in sorted(entries.items()))
    return hashlib.sha256(manifest.encode()).hexdigest()


def _segments(tokenizer, texts: list[str], window: int) -> list[dict]:
    """用原文字符偏移切片。切口会改变分词，因此每段都按最终输入重新核算。"""
    capacity = window - tokenizer.num_special_tokens_to_add(pair=False)
    segments = []
    for index, text in enumerate(texts):
        start = 0
        offsets = tokenizer(
            text,
            truncation=False,
            add_special_tokens=False,
            return_offsets_mapping=True,
            verbose=False,
        )["offset_mapping"]
        if not offsets or capacity < 1:
            raise EmbeddingError("UNSPLITTABLE_INPUT")
        cursor = 0
        while start < len(text):
            while cursor < len(offsets) and offsets[cursor][1] <= start:
                cursor += 1
            end = len(text)
            if cursor + capacity < len(offsets):
                end = offsets[cursor + capacity - 1][1]
                # 优先保留句子完整，在可用窗口的后半段回查断句符。
                stop = max(text.rfind(c, (start + end) // 2, end) for c in _BREAKS)
                if stop >= start:
                    end = stop + 1
            while end > start:
                piece = text[start:end]
                count = len(tokenizer(piece, truncation=False, verbose=False)["input_ids"])
                if count <= window:
                    break
                end -= max(1, count - window)
            if end <= start or not text[start:end].strip():
                raise EmbeddingError("UNSPLITTABLE_INPUT")
            segments.append({"source": index, "start": start, "end": end, "tokens": count})
            start = end
    return segments


def _offline():
    # 在首次导入 Transformers / FlagEmbedding 之前生效。服务独立，不修改全局配置文件。
    os.environ.update(
        HF_HUB_OFFLINE="1",
        HF_DATASETS_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
    )


class EmbeddingEngine:
    def __init__(
        self, device: str = "auto", *, directory: Path = MODEL_DIR, batch_size: int = BATCH_LIMIT
    ):
        if device not in ("auto", "cpu", "cuda") or not 1 <= batch_size <= BATCH_LIMIT:
            raise EmbeddingError("INVALID_CONFIGURATION")
        self._requested = device
        self._directory = directory
        self._batch_size = batch_size
        self._lock = threading.RLock()
        self._encoder = None
        self._device = None
        self._digest = None
        self._reason = None
        self._last_error = None

    def status(self) -> dict:
        """读取状态不触发模型加载。"""
        with self._lock:
            return {
                "model": "BAAI/bge-m3",
                "ready": self._encoder is not None,
                "device": self._device,
                "precision": {"cpu": "fp32", "cuda": "fp16"}.get(self._device),
                "version": self._version() if self._encoder else None,
                "dimension": DIMENSION,
                "pooling": "cls",
                "normalized": True,
                "window": WINDOW,
                "batch_size": self._batch_size,
                "fallback": self._reason,
                "error": self._last_error,
                "missing_files": (
                    missing_files(self._directory) if self._last_error == "MODEL_MISSING" else []
                ),
            }

    def _version(self) -> str:
        implementation = f"flag-{version('FlagEmbedding')}/tokenizers-{version('tokenizers')}"
        precision = "fp16" if self._device == "cuda" else "fp32"
        return f"bge-m3/{self._digest}/{implementation}/cls/l2/{DIMENSION}/{precision}"

    def load(self) -> dict:
        with self._lock:
            if self._encoder is None:
                try:
                    self._load()
                except EmbeddingError as exc:
                    self._last_error = exc.code
                    raise
                except MemoryError:
                    self._last_error = "CPU_CAPACITY"
                    raise EmbeddingError(self._last_error) from None
                except (
                    OSError,
                    ImportError,
                    RuntimeError,
                    LookupError,
                    ValueError,
                    TypeError,
                    AttributeError,
                ):
                    self._last_error = "MODEL_LOAD_FAILED"
                    raise EmbeddingError(self._last_error) from None
                self._last_error = None
            return self.status()

    def _load(self):
        self._digest = _verify(self._directory)
        _offline()
        import torch
        from FlagEmbedding import BGEM3FlagModel

        use_cuda = (
            self._requested != "cpu"
            and self._reason != "GPU_CAPACITY"
            and torch.cuda.is_available()
        )
        if not use_cuda and self._requested == "cuda":
            raise EmbeddingError("GPU_UNAVAILABLE")
        if not use_cuda and self._requested == "auto" and self._reason is None:
            self._reason = "GPU_UNAVAILABLE"
        encoder = BGEM3FlagModel(
            str(self._directory),
            devices="cpu",
            use_fp16=False,
            normalize_embeddings=True,
            pooling_method="cls",
            trust_remote_code=False,
            query_max_length=WINDOW,
            passage_max_length=WINDOW,
        )
        if not encoder.tokenizer.is_fast or encoder.tokenizer.model_max_length != WINDOW:
            raise EmbeddingError("MODEL_UNVERIFIED")
        encoder.model.eval()
        if use_cuda:
            try:
                encoder.model.to(device="cuda", dtype=torch.float16)
            except torch.cuda.OutOfMemoryError:
                if self._requested == "cuda":
                    raise EmbeddingError("GPU_CAPACITY") from None
                self._reason = "GPU_CAPACITY"
            if self._reason == "GPU_CAPACITY":
                del encoder
                torch.cuda.empty_cache()
                return self._load()
        if not use_cuda:
            encoder.model.to(device="cpu", dtype=torch.float32)
        self._device = "cuda" if use_cuda else "cpu"
        self._encoder = encoder

    def _infer(self, pieces: list[str]) -> list[list[float]]:
        import torch

        # FlagEmbedding 的高层 encode 会自动截断并自行重试。直接调用其稠密推理头，
        # 由网关统一控制窗口、批量与资源不足处理，每个批次仅执行一次前向计算。
        with torch.inference_mode():
            batch = self._encoder.tokenizer(
                pieces, padding=True, truncation=False, return_tensors="pt", verbose=False
            )
            if batch["input_ids"].shape[1] > WINDOW:
                raise EmbeddingError("UNSPLITTABLE_INPUT")
            output = self._encoder.model(
                batch.to(self._device),
                return_dense=True,
                return_sparse=False,
                return_colbert_vecs=False,
            )["dense_vecs"].float()
            if (
                output.shape != (len(pieces), DIMENSION)
                or not torch.isfinite(output).all()
                or torch.any(torch.linalg.vector_norm(output, dim=1) < 1e-8)
            ):
                raise EmbeddingError("INVALID_EMBEDDING")
            return torch.nn.functional.normalize(output, dim=1).cpu().tolist()

    def _embed_segments(self, texts, segments):
        import torch

        # 以实际最长片段限制填充量，超长片段单独运行。
        vectors = []
        sizes = []
        while len(vectors) < len(segments):
            start = len(vectors)
            selected = segments[start : start + self._batch_size]
            while len(selected) > 1 and len(selected) * max(x["tokens"] for x in selected) > WINDOW:
                selected = selected[: len(selected) // 2]
            pieces = [texts[s["source"]][s["start"] : s["end"]] for s in selected]
            try:
                vectors.extend(self._infer(pieces))
                sizes.append(len(pieces))
                continue
            except torch.cuda.OutOfMemoryError:
                if self._device != "cuda":
                    raise EmbeddingError("CPU_CAPACITY") from None
            # 离开异常块再回收显存，避免异常栈仍持有张量。
            if len(selected) > 1:
                self._batch_size = len(selected) // 2
                self._reason = "REDUCED_BATCH"
                torch.cuda.empty_cache()
                continue
            if self._requested != "auto":
                raise EmbeddingError("GPU_CAPACITY")
            self._encoder = None
            torch.cuda.empty_cache()
            self._reason = "GPU_CAPACITY"
            self.load()
            # 切换精度后重算本次请求，保证一个结果中只有一种版本。
            vectors.clear()
            sizes.clear()
        return vectors, sizes

    def embed(self, texts: list[str], *, expected_version: str | None = None) -> dict:
        """返回向量、来源位置及计量信息，不回传原文。"""
        if (
            not isinstance(texts, list)
            or not texts
            or any(not isinstance(t, str) or not t.strip() for t in texts)
        ):
            raise EmbeddingError("INVALID_INPUT")
        with self._lock:
            t0 = perf_counter()
            self.load()
            import psutil
            import torch

            if expected_version is not None and expected_version != self._version():
                raise EmbeddingError("MODEL_VERSION_CHANGED")
            if self._device == "cuda":
                torch.cuda.reset_peak_memory_stats()
            try:
                segments = _segments(self._encoder.tokenizer, texts, WINDOW)
                vectors, batches = self._embed_segments(texts, segments)
            except EmbeddingError:
                raise
            except MemoryError:
                raise EmbeddingError("CPU_CAPACITY") from None
            except (RuntimeError, LookupError, ValueError, TypeError, OSError, OverflowError):
                raise EmbeddingError("LOCAL_INFERENCE_FAILED") from None
            status = self.status()
            if expected_version is not None and expected_version != status["version"]:
                raise EmbeddingError("MODEL_VERSION_CHANGED")
            return {
                "version": status["version"],
                "vectors": vectors,
                "segments": segments,
                "usage": {
                    "model": status["model"],
                    "device": self._device,
                    "precision": status["precision"],
                    "batch_sizes": batches,
                    "input_tokens": sum(s["tokens"] for s in segments),
                    "texts": len(texts),
                    "vectors": len(vectors),
                    "elapsed_ms": round((perf_counter() - t0) * 1000, 2),
                    "rss_bytes": psutil.Process().memory_info().rss,
                    "peak_cuda_bytes": (
                        torch.cuda.max_memory_allocated() if self._device == "cuda" else None
                    ),
                    "cloud_cost": 0,
                    "fallback": self._reason,
                },
            }

    def encode(self, texts: list[str]) -> list[list[float]]:
        """仅供一条输入对应一个向量的调用方，长输入须用 embed 获取分片位置。"""
        response = self.embed(texts)
        if len(response["segments"]) != len(texts):
            raise EmbeddingError("SEGMENT_MAP_REQUIRED")
        return response["vectors"]


_instance = EmbeddingEngine()


def get_engine() -> EmbeddingEngine:
    return _instance
