"""日常法律论证的零费用本机通道。只使用标准库，独立子进程，无代理、重定向或重试。"""

import hashlib
import http.client
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

REGISTRY = Path(__file__).resolve().parents[2] / ".local" / "argument-local.json"
LIMIT = 1_000_000


def require(valid):
    if not valid:
        raise ValueError("ARGUMENT_GATEWAY_REFUSED")


def _object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def _read(raw):
    require(0 < len(raw) <= LIMIT)
    obj = json.loads(raw, object_pairs_hook=_object)
    require(type(obj) is dict)
    return obj


def registration(practice=False):
    """登记由部署者在本机试评后签发。端口和验证记录只留在网关。"""
    raw = (REGISTRY.with_name("practice-local.json") if practice else REGISTRY).read_bytes()
    cfg = _read(raw)
    require(
        set(cfg)
        == {
            "model",
            "version",
            "port",
            "verified_until",
            "verification",
            "zero_fee",
            "context_tokens",
        }
    )
    model, version, port = cfg["model"], cfg["version"], cfg["port"]
    require(
        cfg["verification"] == ("PRACTICE_ZH_JSON_V1" if practice else "ARGUMENT_ZH_JSON_V2")
        and cfg["zero_fee"] is True
        and type(port) is int
        and 1024 <= port <= 65535
        and type(cfg["context_tokens"]) is int
        and cfg["context_tokens"] >= 8192
        and re.fullmatch(r"[\w.:-][\w./:-]{1,119}", model, re.ASCII)
        and re.fullmatch(r"[\w.-]{2,64}", version, re.ASCII)
        and version in model
        and "latest" not in model.lower()
        and not re.search("bge|embed|rerank", model, re.IGNORECASE)
        and datetime.fromisoformat(cfg["verified_until"]) > datetime.now(UTC)
    )
    out = min(8000, cfg["context_tokens"] // 4)
    return port, {
        "route_id": "local-verified",
        "model": model,
        "version": version,
        "binding": hashlib.sha256(raw).hexdigest(),
        "input_limit": min(48000, cfg["context_tokens"] - out),
        "output_limit": out,
        "timeout": 120,
    }


def execute(request):
    practice = request.get("purpose") == "PRACTICE"
    port, route = registration(practice)
    if request == {"action": "route", "purpose": "PRACTICE"}:
        return route
    if request == {"action": "route"}:
        return route
    require(
        set(request) == {"action", "purpose", "route", "timeout", "system", "packet"}
        and request["purpose"] in ("ARGUMENT", "PRACTICE")
        and request["action"] == "generate"
        and request["route"] == route
        and type(request["timeout"]) is int
        and 1 <= request["timeout"] <= route["timeout"]
        and type(request["system"]) is str
        and request["system"].strip()
    )
    packet = request["packet"]
    require(
        set(packet) == {"phase", "context"}
        and type(packet["context"]) is dict
        and packet["context"].get("practice", False) is practice
        and (not practice or packet["phase"] in ("preread", "challenge", "followup", "review"))
        and packet["phase"]
        in ("draft", "challenge", "response", "preread", "review", "followup", "rebuttal")
    )
    content = json.dumps(
        packet["context"], ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    # 已验证的模型须满足 UTF-8 字节上界和 512 个模板令牌余量。超长不截断。
    require(len(request["system"].encode()) + len(content.encode()) + 512 <= route["input_limit"])
    payload = json.dumps(
        {
            "model": route["model"],
            "temperature": 0,
            "stream": False,
            "max_tokens": route["output_limit"],
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": request["system"]},
                {"role": "user", "content": content},
            ],
        },
        ensure_ascii=False,
    ).encode()
    # 只连接固定 IPv4 回环，禁止读取系统环境的 HTTP_PROXY 和厂商凭据。
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=request["timeout"])
    try:
        conn.request("POST", "/v1/chat/completions", payload, {"Content-Type": "application/json"})
        response = conn.getresponse()
        require(response.status == 200)
        reply = _read(response.read(LIMIT + 1))
    finally:
        conn.close()
    require(reply["model"] == route["model"])
    usage = reply["usage"]
    choices = reply.get("choices")
    result = choices[0] if isinstance(choices, list) and len(choices) == 1 else None
    msg = result.get("message") if isinstance(result, dict) else None
    complete = (
        isinstance(result, dict)
        and result.get("finish_reason") == "stop"
        and isinstance(msg, dict)
        and msg.get("role") == "assistant"
        and not msg.get("tool_calls")
        and not msg.get("function_call")
        and not msg.get("refusal")
        and type(msg.get("content")) is str
    )
    n, m = usage["prompt_tokens"], usage["completion_tokens"]
    require(
        type(n) is int
        and 0 < n <= route["input_limit"]
        and type(m) is int
        and 0 < m <= route["output_limit"]
        and usage.get("total_tokens", n + m) == n + m
    )
    return {
        "model": route["model"],
        "version": route["version"],
        "input_tokens": n,
        "output_tokens": m,
        "content": msg["content"] if complete else None,
    }


if __name__ == "__main__":
    try:
        data = _read(sys.stdin.buffer.read(LIMIT + 1))
        sys.stdout.buffer.write(
            json.dumps(execute(data), ensure_ascii=False, allow_nan=False).encode()
        )
    except Exception:  # noqa: BLE001  异常中可能有卷宗或部署细节
        sys.exit(1)
