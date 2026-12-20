"""本机验收入口。默认不调用外网，只有指定批次能使用登记的 L1 合成样本。"""

from decimal import Decimal
from time import monotonic
from typing import Protocol

from . import providers, transport
from .policy import (
    DEPLOYMENT,
    PROBE_BATCH,
    PROBE_CAPABILITIES,
    ROUTES,
    SAMPLE_VERSION,
    Approval,
    Refused,
    allow_cloud,
    asr_timeout,
    next_call,
)
from .pricing import estimate, reserve_cny

APPROVAL = PROBE_BATCH


class ProbeLedger(Protocol):
    """业务端负责持久批次、三层预算、授权和幂等回执。"""

    def reserve(self, model: str, capability: str, upper: Decimal) -> str: ...
    def settle(self, call_id: str, result: dict) -> None: ...
    def checkpoint(self, call_id: str, task_id: str) -> None: ...
    def can_resume(self, call_id: str, task_id: str) -> bool: ...


def _result(cap: str, outcome: str) -> dict:
    return {
        "capability": cap,
        "model": ROUTES[cap].model,
        "sample_id": SAMPLE_VERSION + "-" + cap,
        "outcome": outcome,
        "status": "blocked",
        "error_code": None,
        "request_id": None,
        "usage": {},
        "cost": "0.000000",
        "elapsed_ms": 0,
    }


def _receipt(raw: dict, key: str) -> str:
    return providers.safe_id(raw.get("request_id") or raw.get("id"), key)


def _approved(
    cap: str, cfg: providers.Config, ref: str | None, scope: Approval, payload: bytes
) -> str:
    target = providers.endpoint(cap, cfg)
    allow_cloud(
        scope,
        cap,
        SAMPLE_VERSION + "-" + cap,
        payload,
        providers.sample(cap, ref),
    )
    return target


def _perform(
    cap: str,
    ledger: ProbeLedger,
    approval: str,
    *,
    resumed: tuple[str, str] | None = None,
) -> dict:
    start = monotonic()
    record = _result(cap, "cloud")
    call_id = None
    dispatched = False
    try:
        if approval != APPROVAL or cap not in PROBE_CAPABILITIES:
            raise Refused("NOT_APPROVED")
        route = ROUTES[cap]
        cfg, invalid = providers.resolve(cap)
        if invalid or cfg is None:
            record["missing"] = invalid
            raise Refused("CONFIG")
        timeout = None
        if cap == "asr":
            _, duration = providers.audio_data()
            timeout = asr_timeout(duration, 2)
        deadline = start + (timeout or route.seconds)
        if resumed:
            stored_call, task_id = resumed
            providers.safe_id(task_id, cfg.key)
            if cap != "asr" or ledger.can_resume(stored_call, task_id) is not True:
                raise Refused("RESUME_DENIED")
            call_id = stored_call
            dispatched = True
            record.update(provider_task_id=task_id, request_id=task_id, cost=None)
            raw = transport.poll_asr(cfg.key, task_id, record, deadline)
        else:
            # 唯一实测载荷由程序内置。模型与样本编号均固定，外界不能提供正文或 URL。
            permitted = frozenset({route.model})
            plan = next_call(
                cap,
                (),
                permitted=permitted,
                remaining_seconds=deadline - monotonic(),
                total_calls=1,
                funded=True,
                asr_seconds=timeout,
                probe_only=True,
            )
            if plan.action != "send" or plan.model != route.model:
                raise Refused("BLOCKED")
            upper = reserve_cny(cap)
            record["upper_cny"] = str(upper)
            try:
                call_id = ledger.reserve(route.model, cap, upper)
            except ValueError:
                raise Refused("BATCH_OR_BUDGET_DENIED") from None
            if not isinstance(call_id, str) or not call_id:
                call_id = None
                raise Refused("INVALID_RESERVATION")
            scope = Approval(
                DEPLOYMENT, cap, route.model, record["sample_id"], "L1", ("L1",), True, True
            )
            # ASR 只允许固定散列的短语，上传策略必须限定临时私有对象。
            ref = transport.private_audio(cfg.key, deadline) if cap == "asr" else None
            payload = providers.sample(cap, ref)
            target = _approved(cap, cfg, ref, scope, payload)
            if reserve_cny(cap) != upper or monotonic() >= deadline:
                raise Refused("STALE_LIMIT")
            dispatched = True
            record["cost"] = None
            raw = transport.request(
                target, deadline=deadline, key=cfg.key, body=payload, asynchronous=cap == "asr"
            )
            if cap == "asr":
                task_id = providers.safe_id(raw["output"]["task_id"], cfg.key)
                record["provider_task_id"] = task_id
                ledger.checkpoint(call_id, task_id)
                record["request_id"] = _receipt(raw, cfg.key)
                raw = transport.poll_asr(cfg.key, task_id, record, deadline)
            else:
                record["request_id"] = _receipt(raw, cfg.key)
        usage = providers.measured(cap, raw)
        record.update(estimate(cap, usage))
        record["usage"] = usage
        record["model_version"] = providers.validate(cap, raw)
        record["status"] = "ok"
    except Exception as exc:  # noqa: BLE001 - external SDKs and persistence callbacks are not trusted
        # 任何外部异常都可能包含请求正文、签名链接或供应商配置，禁止透传。
        code = (
            exc.args[0]
            if isinstance(exc, Refused)
            else ("TIMEOUT" if isinstance(exc, TimeoutError) else "PROVIDER_ERROR")
        )
        status = "blocked"
        if dispatched:
            status = "pending" if record["cost"] is None else "failed"
        record.update(status=status, error_code=code)
    record["elapsed_ms"] = round((monotonic() - start) * 1000)
    if call_id is not None:
        record["call_id"] = call_id
        # 回执失败绝不重新请求。保留调用号及经清洗的用量供原调用补账。
        try:
            ledger.settle(call_id, record.copy())
        except Exception:  # noqa: BLE001 - keep the original sanitized receipt for reconciliation
            record.update(status="pending", error_code="LEDGER_PENDING")
    return record


def probe(capability: str, ledger: ProbeLedger, *, approval: str = "") -> dict:
    """仅受控命令使用。普通页面、启动检查与消息消费者不应调用。"""
    if capability not in ROUTES:
        raise Refused("UNKNOWN_CAPABILITY")
    return _perform(capability, ledger, approval)


def resume_asr(call_id: str, task_id: str, ledger: ProbeLedger, *, approval: str = "") -> dict:
    return _perform("asr", ledger, approval, resumed=(call_id, task_id))


def simulate(capability: str) -> dict:
    """合成响应只验证协议，绝不作为模型实测记录或真实计费用量。"""
    cap = capability
    if cap not in ROUTES:
        raise Refused("UNKNOWN_CAPABILITY")
    start = monotonic()
    result = _result(cap, "offline")
    if cap == "embedding":
        # 本机真实向量验证由独立的 EmbeddingEngine 执行。
        result.update(status="ok", dimensions=1024)
        return result
    try:
        ref = "oss://dashscope-instant/fake/caseaxis-v05.wav" if cap == "asr" else None
        providers.sample(cap, ref)
        if cap == "rerank":
            raw = {
                "output": {
                    "results": [{"index": i, "relevance_score": 0.9 - i * 0.2} for i in range(3)]
                },
                "usage": {"total_tokens": 12},
            }
        elif cap == "asr":
            _, seconds = providers.audio_data()
            raw = {
                "usage": {"duration": seconds},
                "transcripts": [
                    {
                        "channel_id": 0,
                        "text": "你好，今天是星期三。",
                        "sentences": [{"begin_time": 0, "end_time": 3200}],
                    }
                ],
            }
        else:
            raw = {
                "model": ROUTES[cap].model,
                "usage": {"prompt_tokens": 12, "completion_tokens": 2},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "4268" if cap == "ocr" else "42",
                        },
                        "finish_reason": "stop",
                    }
                ],
            }
        providers.validate(cap, raw)
        result.update(usage=providers.measured(cap, raw), status="ok")
    except (OSError, ValueError, KeyError, TypeError):
        result.update(status="failed", error_code="OFFLINE_PROTOCOL_FAILED")
    result["elapsed_ms"] = round((monotonic() - start) * 1000)
    return result


def diagnostics() -> dict:
    """只返回配置有效性与离线结果。其他证据由持久账本和本地引擎提供。"""
    result = {}
    for cap, route in ROUTES.items():
        try:
            _, missing = providers.resolve(cap)
        except (OSError, ValueError):
            missing = ["ENV_FILE"]
        is_local = route.vendor == "LOCAL"
        result[cap] = {
            "model": route.model,
            "configured": None if is_local else not missing,
            "missing": missing,
            "protocol": simulate(cap)["status"],
            "local": "not_tested" if is_local else "not_applicable",
            "cloud": "not_applicable" if is_local else "not_tested",
        }
    return result
