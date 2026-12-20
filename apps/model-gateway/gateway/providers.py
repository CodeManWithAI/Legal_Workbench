"""仅适配登记的 V0.5 连通性样本，不提供任意输入或自定义网络目标。"""

import base64
import hashlib
import io
import json
import math
import re
import wave
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values
from PIL import Image, ImageDraw, ImageFont

from .policy import ROUTES, Refused
from .pricing import RATES

ENV_PATH = Path(__file__).resolve().parents[4] / ".env"
DASH = "https://dashscope.aliyuncs.com"
DASH_API = DASH + "/api/v1"
BASES = {
    "DEEPSEEK": ("https://api.deepseek.com", "https://api.deepseek.com/v1"),
    "ZAI": ("https://api.z.ai/api/paas/v4",),
    "DASHSCOPE": (DASH + "/compatible-mode/v1",),
}
PROMPTS = {
    "L0": "Reply only with 42.",
    "L1": "合同约定借款42元。只回复金额数字。",
    "L2": "20+22=? 只回复数字。",
    "L3": "40+2=? 只回复数字。",
}
DOCS = ("苹果是水果。", "蓝色。", "今天下雨。")
AUDIO_SHA256 = "97278adedadda64b20aecc090e238c19b500252cf9cebb49d58edd3920f2d8a9"


@dataclass(frozen=True, slots=True)
class Config:
    base: str
    key: str = field(repr=False)


def resolve(cap: str) -> tuple[Config | None, list[str]]:
    route = ROUTES[cap]
    if route.vendor == "LOCAL":
        return None, []
    settings = dotenv_values(ENV_PATH, interpolate=False, encoding="utf-8-sig")
    base_name = route.vendor + "_BASE_URL"
    key_name = route.vendor + "_API_KEY"
    model_name = "MODEL_" + cap.upper()
    key = settings.get(key_name) or ""
    base = (settings.get(base_name) or "").removesuffix("/")
    invalid = []
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        invalid.append(key_name)
    if base not in BASES[route.vendor]:
        invalid.append(base_name)
    if settings.get(model_name) != route.model:
        invalid.append(model_name)
    if invalid:
        return None, invalid
    return Config(base, key), []


def endpoint(cap: str, cfg: Config) -> str:
    if cfg.base not in BASES[ROUTES[cap].vendor]:
        raise Refused("ENDPOINT_FORBIDDEN")
    if cap == "rerank":
        return DASH_API + "/services/rerank/text-rerank/text-rerank"
    if cap == "asr":
        return DASH_API + "/services/audio/asr/transcription"
    return cfg.base + "/chat/completions"


@lru_cache(maxsize=1)
def image_data() -> str:
    """运行时绘制纯数字，不读外部图片、元数据或字体。"""
    image = Image.new("RGB", (336, 112), "white")
    ImageDraw.Draw(image).text(
        (168, 56), "4268", font=ImageFont.load_default(size=76), fill="black", anchor="mm"
    )
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def audio_data() -> tuple[bytes, int]:
    data = Path(__file__).with_name("synthetic.wav").read_bytes()
    if hashlib.sha256(data).hexdigest() != AUDIO_SHA256:
        raise Refused("SAMPLE_MISMATCH")
    with wave.open(io.BytesIO(data)) as wav:
        duration = math.ceil(wav.getnframes() / wav.getframerate())
        if wav.getnchannels() != 1 or wav.getframerate() != 16000 or duration != 4:
            raise Refused("INVALID_AUDIO")
    return data, duration


def canonical(body: dict) -> bytes:
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def sample(cap: str, audio_ref: str | None = None) -> bytes:
    model = ROUTES[cap].model
    if cap == "asr":
        if not audio_ref or not re.fullmatch(r"oss://[A-Za-z0-9_/-]+/caseaxis-v05\.wav", audio_ref):
            raise Refused("PRIVATE_SAMPLE_REQUIRED")
        return canonical(
            {
                "model": model,
                "input": {"file_urls": [audio_ref]},
                "parameters": {"channel_id": [0], "language_hints": ["zh"]},
            }
        )
    if cap == "rerank":
        return canonical(
            {
                "model": model,
                "input": {"query": "水果", "documents": DOCS},
                "parameters": {"top_n": 3, "return_documents": False},
            }
        )
    if cap == "ocr":
        content = [
            {"type": "image_url", "image_url": {"url": image_data()}, "max_pixels": 336 * 112},
            {"type": "text", "text": "Read the digits. Output digits only."},
        ]
        options = {}
    elif cap in PROMPTS:
        content = PROMPTS[cap]
        options = (
            {"thinking": {"type": "disabled"}}
            if cap in ("L0", "L2")
            else {"reasoning_effort": "low"}
        )
    else:
        raise Refused("NO_CLOUD_ROUTE")
    return canonical(
        {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "stream": False,
            "max_tokens": RATES["L0" if cap == "L2" else cap].output_cap,
            **options,
        }
    )


def safe_id(value: str, key: str = "") -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value)
        or (key and key in value)
    ):
        raise Refused("INVALID_RECEIPT_ID")
    return value


def measured(cap: str, raw: dict) -> dict:
    """解析用量独立于输出校验，避免因结果无效而漏记已发生的费用。"""
    usage = raw["usage"]
    if cap == "asr":
        return {"seconds": usage["duration"]}
    if cap == "rerank":
        return {
            "input_tokens": usage["total_tokens"],
            "output_tokens": 0,
            "cached_tokens": 0,
            "documents": len(DOCS),
        }
    incoming, outgoing = usage["prompt_tokens"], usage["completion_tokens"]
    if (
        type(incoming) is not int
        or type(outgoing) is not int
        or ("total_tokens" in usage and usage["total_tokens"] != incoming + outgoing)
    ):
        raise Refused("INVALID_USAGE")
    cache = usage.get("prompt_cache_hit_tokens")
    if cache is None:
        cache = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    if (
        "prompt_cache_miss_tokens" in usage
        and usage["prompt_cache_miss_tokens"] + cache != incoming
    ):
        raise Refused("INVALID_CACHE")
    return {
        "input_tokens": incoming,
        "output_tokens": outgoing,
        "cached_tokens": cache,
        **({"pages": 1} if cap == "ocr" else {}),
    }


def validate(cap: str, raw: dict) -> str:
    """只返回受控版本名。响应正文、候选文档、思考内容不进入业务消息和日志。"""
    version = raw.get("model", ROUTES[cap].model)
    if version != ROUTES[cap].model and not (
        cap == "ocr" and version in {"qwen-vl-ocr-2025-11-20", "qwen-vl-ocr-2024-10-28"}
    ):
        raise Refused("MODEL_MISMATCH")
    if cap == "rerank":
        rows = raw["output"]["results"]
        order = [item["index"] for item in rows]
        scores = [item["relevance_score"] for item in rows]
        if (
            len(rows) != len(DOCS)
            or not all(type(i) is int for i in order)
            or sorted(order) != list(range(len(DOCS)))
            or order[0] != 0
            or not all(type(v) in (float, int) and math.isfinite(v) for v in scores)
            or sorted(scores, reverse=True) != scores
        ):
            raise Refused("INVALID_RANKING")
    elif cap == "asr":
        tracks = raw["transcripts"]
        if len(tracks) != 1 or tracks[0].get("channel_id", 0) != 0:
            raise Refused("INVALID_TRANSCRIPT")
        track = tracks[0]
        if "星期三" not in track["text"] or not track["sentences"]:
            raise Refused("INVALID_TRANSCRIPT")
        for seg in track["sentences"]:
            if not 0 <= seg["begin_time"] < seg["end_time"] <= 4000:
                raise Refused("INVALID_TIMESTAMPS")
    else:
        (choice,) = raw["choices"]
        message = choice["message"]
        if (
            choice.get("finish_reason") != "stop"
            or message.get("role") != "assistant"
            or message.get("tool_calls")
            or message.get("function_call")
            or message["content"].strip() != ("4268" if cap == "ocr" else "42")
        ):
            raise Refused("INVALID_RESPONSE")
    return version
