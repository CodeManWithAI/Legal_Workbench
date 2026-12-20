"""V0.5 的路由、授权和单次输入上限。真实云服务只接收登记过的合成样本。"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True, slots=True)
class Route:
    model: str
    vendor: str
    seconds: int | None
    retries: int
    backup: str | None = None


FLASH = "deepseek-flash"
LEGAL = "glm-5.3-flashx-legal"
REVIEW = "glm-5.4"
ROUTES = {
    "L0": Route(FLASH, "DEEPSEEK", 30, 3, LEGAL),
    "L1": Route(LEGAL, "ZAI", 60, 2, FLASH),
    "L2": Route(FLASH, "DEEPSEEK", 120, 2, REVIEW),
    "L3": Route(REVIEW, "ZAI", 180, 2, FLASH),
    "embedding": Route("bge-m3", "LOCAL", 30, 3),
    "rerank": Route("qwen3-rerank", "DASHSCOPE", 30, 3),
    "ocr": Route("qwen-vl-ocr", "DASHSCOPE", 90, 2),
    "asr": Route("paraformer-v2", "DASHSCOPE", None, 2),
}
# 两档 Flash 共享同一物理连通性记录，L2 的路由测试单独报告。
PROBE_CAPABILITIES = ("L0", "L1", "L3", "rerank", "ocr", "asr")
DEPLOYMENT = "synthetic-l1"
SAMPLE_VERSION = "v05-20261220"
BATCH_LIMIT = Decimal("0.10")
PROBE_BATCH = "caseaxis-v05-six-models-20261220"
PROBE_CONFIRM = "V05-SYNTHETIC-ONLY"


class Refused(ValueError):
    """只携带网关内部的固定原因码，禁止包含供应商响应或地址。"""


@dataclass(frozen=True, slots=True)
class Approval:
    """由受控命令和服务端账本提供。禁止把浏览器或工作消息解包为授权。"""

    deployment: str
    capability: str
    model: str
    sample: str
    case_level: str
    source_levels: tuple[str, ...]
    authorized: bool
    current: bool


def allow_cloud(scope: Approval, capability: str, sample: str, candidate: bytes, registered: bytes):
    """只允许逐字相同的最终载荷。即使声明 L1 也不能拼接其他上下文或工具参数。"""
    if capability not in PROBE_CAPABILITIES or scope.deployment != DEPLOYMENT:
        raise Refused("NO_CLOUD_ROUTE")
    if scope.authorized is not True or scope.current is not True:
        raise Refused("GRANT_STALE")
    if (scope.capability, scope.model, scope.sample) != (
        capability,
        ROUTES[capability].model,
        sample,
    ):
        raise Refused("SCOPE_MISMATCH")
    if not scope.source_levels or any(
        level != "L1" for level in (scope.case_level, *scope.source_levels)
    ):
        raise Refused("DATA_CLASSIFICATION")
    if not registered or type(candidate) is not bytes or candidate != registered:
        raise Refused("UNREGISTERED_CONTENT")


# 输入与输出分别计入限额，系统、工具及历史的完整开销须在装入证据之前扣除。
TOKEN_LIMITS = {
    "classification": (4_000, 1_000),
    "extraction": (16_000, 4_000),
    "mining": (32_000, 8_000),
    "contradiction": (32_000, 8_000),
    "legal": (48_000, 8_000),
    "opposition": (64_000, 16_000),
    "neutral": (64_000, 16_000),
    "strategy": (64_000, 16_000),
}


@dataclass(frozen=True, slots=True)
class Span:
    """来源标识和原文 token 的半开区间。相反材料使用不同的来源位置。"""

    source: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Packing:
    batches: tuple[tuple[Span, ...], ...]
    output_tokens: int
    uncovered: tuple[Span, ...]


def pack(
    task: str,
    spans: tuple[Span, ...],
    *,
    window: int,
    system: int,
    tools: int,
    history: int,
    max_batches: int,
    output_cap: int | None = None,
    default_output: int = 2048,
) -> Packing:
    """按实际分词数规划。模型切换后须以新分词器、窗口和任务剩余额度重新调用。"""
    limits = [window, max_batches, default_output]
    if output_cap is not None:
        limits.append(output_cap)
    if any(type(v) is not int or v <= 0 for v in limits) or any(
        type(v) is not int or v < 0 for v in (system, tools, history)
    ):
        raise Refused("INVALID_LIMITS")
    max_input, output = TOKEN_LIMITS.get(task, (window, default_output))
    # 明确要求的输出若在备用模型上无法预留，禁止自行缩短后宣称完整。
    room = min(max_input, window - output) - system - tools - history
    unique = tuple(dict.fromkeys(spans))
    if any(
        not s.source
        or type(s.start) is not int
        or type(s.end) is not int
        or not 0 <= s.start < s.end
        for s in unique
    ):
        raise Refused("INVALID_SOURCE")
    if room <= 0 or (output_cap is not None and output > output_cap):
        raise Refused("CONTEXT_UNAVAILABLE")
    batches: list[list[Span]] = []
    missing: list[Span] = []
    free = 0
    for span in unique:
        cursor = span.start
        while cursor < span.end:
            if free == 0:
                if len(batches) >= max_batches:
                    missing.append(Span(span.source, cursor, span.end))
                    break
                batches.append([])
                free = room
            end = min(cursor + free, span.end)
            batches[-1].append(Span(span.source, cursor, end))
            free -= end - cursor
            cursor = end
    return Packing(tuple(map(tuple, batches)), output, tuple(missing))


def asr_timeout(duration: int, seconds_per_audio_second: int | None) -> int:
    if (
        type(duration) is not int
        or duration <= 0
        or type(seconds_per_audio_second) is not int
        or seconds_per_audio_second <= 0
    ):
        raise Refused("ASR_TIMEOUT_REQUIRED")
    return 30 + seconds_per_audio_second * duration


@dataclass(frozen=True, slots=True)
class Attempt:
    """一次真实发送或一次离线模拟。发送意图不明时必须先对账。"""

    model: str
    outcome: Literal["timeout", "transient", "limit", "auth", "invalid", "unknown", "ok"]
    safe_to_repeat: bool = False
    retry_after: int = 0


@dataclass(frozen=True, slots=True)
class Next:
    action: str
    model: str | None = None
    timeout: int = 0
    delay: float = 0
    lower_concurrency: bool = False


def next_call(
    capability: str,
    history: tuple[Attempt, ...],
    *,
    permitted: frozenset[str],
    remaining_seconds: float,
    total_calls: int,
    funded: bool,
    backup_calls: int = 0,
    asr_seconds: int | None = None,
    asr_task_id: str | None = None,
    probe_only: bool = False,
    jitter: float = 0.0,
) -> Next:
    """以已落库的全部尝试重新决策。permitted 只含当前授权、版本、质量复核后保留的模型。"""
    route = ROUTES[capability]
    if not permitted or not funded or remaining_seconds <= 0:
        return Next("blocked")
    if capability == "asr" and asr_task_id:
        return Next("query" if route.model in permitted else "blocked")
    timeout = route.seconds or asr_seconds
    if not timeout or timeout <= 0:
        return Next("blocked")
    limited = False
    delay = 0.0
    if history:
        last = history[-1]
        if last.outcome == "ok":
            return Next("done")
        if last.outcome == "unknown":
            return Next("reconcile")
        if last.outcome not in ("timeout", "transient", "limit"):
            return Next("stop")
        if not last.safe_to_repeat:
            return Next("reconcile")
        if probe_only:
            return Next("stop")
        limited = last.outcome == "limit"
        delay = max(2 ** min(len(history) - 1, 5) + max(0, min(jitter, 1)), last.retry_after)
    if len(history) >= total_calls or delay >= remaining_seconds:
        return Next("blocked", lower_concurrency=limited)
    model = route.model
    if len(history) > route.retries or any(h.model != model for h in history):
        # 备用模型只允许明确给出的额外次数，不继承另一档的重试或备用配置。
        if not route.backup:
            return Next(
                {"rerank": "unranked", "ocr": "manual", "asr": "manual"}.get(capability, "paused")
            )
        if route.backup == model or backup_calls <= sum(h.model == route.backup for h in history):
            return Next("exhausted")
        model = route.backup
    if model not in permitted:
        return Next("blocked")
    allowed = int(min(timeout, remaining_seconds - delay))
    if allowed < 1:
        return Next("blocked")
    return Next("send", model, allowed, delay, limited)
