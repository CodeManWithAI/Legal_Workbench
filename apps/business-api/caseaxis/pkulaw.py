"""北大法宝综合检索。外层必须先完成授权、赠分保障与请求登记。"""

import http.client
import json
import re
import time
from datetime import date
from uuid import uuid4

HOST = "apim-gateway.pkulaw.com"
TOOLS = {"law": "search_laws_by_keyword", "case": "search_cases_by_keyword"}
_PATH = "/mcp-law-agg/mcp"
_LIMIT = 2 * 1024 * 1024
_TIMEOUT = 15
_LINK = re.compile(
    r"https://www\.pkulaw\.com/(chl|lar|pfnl)/([0-9a-fA-F]{8,128})\.html"
    r"(?:\?way=mcp)?(?:#tiao_\d+)?"
)


def prepare(kind, query):
    """query 必须由上游从受控主题组装，不能使用用户自由文本。"""
    max_length = 80 if kind == "law" else 40
    if (
        kind not in TOOLS
        or not isinstance(query, str)
        or not query.strip()
        or len(query) > max_length
    ):
        raise ValueError("INVALID_SEARCH")
    if any(not c.isprintable() for c in query):
        raise ValueError("INVALID_SEARCH")
    return {"tool": TOOLS[kind], "arguments": {"fulltext": query}}


def _response(stream, request_id, deadline):
    media = stream.getheader("Content-Type", "").partition(";")[0].strip().lower()
    if media == "application/json":
        raw = stream.read(_LIMIT + 1)
        if len(raw) <= _LIMIT:
            return json.loads(raw)
    elif media == "text/event-stream":
        # 仅接受此请求的 JSON-RPC 响应。忽略进度事件，到首个结果即断开。
        payload = []
        remaining = _LIMIT
        while remaining > 0 and time.monotonic() < deadline:
            line = stream.readline(remaining + 1)
            remaining -= len(line)
            if remaining < 0:
                break
            if line.startswith(b"data:"):
                payload.append(line[5:].strip())
            elif not line.strip() and payload:
                event = json.loads(b"\n".join(payload))
                if isinstance(event, dict) and event.get("id") == request_id:
                    return event
                payload = []
            if not line:
                break
    raise ValueError("UNRECOGNIZED_RESPONSE")


def _account_error(payload):
    if not isinstance(payload, dict):
        return None
    code = payload.get("code")
    if code in (900001, 900002, "900001", "900002"):
        return "limited"
    if code in (900805, "900805"):
        return "denied"
    return None


def _call(token, tool, arguments):
    """单次 HTTPS POST。无自动重试、代理、重定向、翻页或工具发现。"""
    if tool not in (*TOOLS.values(), "get_points_balance", "list_entitlements"):
        return "denied", None
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token):
        return "denied", None
    request_id = uuid4().hex
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        ensure_ascii=False,
    ).encode()
    deadline = time.monotonic() + _TIMEOUT
    conn = http.client.HTTPSConnection(HOST, timeout=_TIMEOUT)
    try:
        conn.request(
            "POST",
            _PATH,
            body,
            {
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        stream = conn.getresponse()
        if stream.status != 200:
            return {401: "denied", 403: "denied", 429: "limited"}.get(
                stream.status, "unknown"
            ), None
        rpc = _response(stream, request_id, deadline)
    finally:
        conn.close()
    if not isinstance(rpc, dict) or rpc.get("id") != request_id or rpc.get("jsonrpc") != "2.0":
        return "unknown", None
    result = rpc.get("result")
    if rpc.get("error") is not None:
        return _account_error(rpc["error"]) or "failed", None
    if not isinstance(result, dict):
        return "failed", None
    classification = _account_error(result.get("structuredContent"))
    if classification:
        return classification, None
    if result.get("isError", False) is not False:
        return "failed", None
    data = result.get("structuredContent")
    if not data:
        # 兼容旧版单一 JSON 文本块，禁止把自然语言说明解释成回执。
        blocks = result.get("content")
        if (
            isinstance(blocks, list)
            and len(blocks) == 1
            and isinstance(blocks[0], dict)
            and blocks[0].get("type") == "text"
        ):
            data = json.loads(blocks[0]["text"])
            classification = _account_error(data)
            if classification:
                return classification, None
    if not isinstance(data, dict) or data.get("error") or data.get("success") is False:
        return "unknown", None
    return "success", data


_ERRORS = (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, RecursionError)


def balance(token):
    """只读本人可用总量，不据此判定赠分、单价或消费来源。"""
    try:
        status, data = _call(token, "get_points_balance", {})
        if status == "success":
            values = [
                data[k] for k in ("available_points", "availablePoints", "balance") if k in data
            ]
            if len(values) == 1 and type(values[0]) is int and 0 <= values[0] <= 2**53 - 1:
                return {"total": values[0]}
    except _ERRORS:
        pass
    return {}


class PriceError(Exception):
    """只使用本地定义的提示，不拼接外部响应或异常。"""


def _price_field(row, camel, snake):
    values = [row[key] for key in (camel, snake) if key in row]
    return values[0] if len(values) == 1 else None


def entitlements(token):
    """一次查价，兼容聚合与旧版字段。缺失、重复或有歧义时不得采用报价。"""
    try:
        status, data = _call(token, "list_entitlements", {})
    except TimeoutError:
        raise PriceError("查价超时，请稍后再试。") from None
    except (OSError, http.client.HTTPException):
        raise PriceError("连接法宝查价服务失败，请检查网络。") from None
    except _ERRORS:
        raise PriceError("无法解析法宝查价响应格式。") from None
    if status != "success":
        raise PriceError(
            {
                "denied": "查价请求被拒绝，请在法宝控制台核对服务授权。",
                "limited": "查价受限，请核对账户限制或稍后再试。",
                "failed": "法宝返回工具错误，请确认账户可用 list_entitlements。",
            }.get(status, "法宝网关未返回可核实的查价响应，请稍后再试。")
        )
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise PriceError("服务清单格式未识别，缺少有效的 items 列表。")
    if not data["items"]:
        raise PriceError("法宝返回空列表，请在控制台核对账户服务。")

    rates = {}
    matched = False
    for kind, service in (("law", "mcp-law"), ("case", "mcp-case")):
        matches = [
            row
            for row in data["items"]
            if isinstance(row, dict) and service in (row.get("server_id"), row.get("serverId"))
        ]
        if not matches:
            continue
        matched = True
        if len(matches) != 1 or _price_field(matches[0], "serverId", "server_id") != service:
            continue
        row = matches[0]
        flags = row.get("enabled"), _price_field(row, "turnedOn", "turned_on")
        price = _price_field(row, "pointsPerCall", "points_per_call")
        if all(type(v) is bool for v in flags) and type(price) is int and 0 <= price < 2**31:
            rates[kind] = {"enabled": all(flags), "points": price}
    if not matched:
        raise PriceError("服务列表中未找到法规或类案关键词服务，请核对服务标识和开通范围。")
    return rates


def price_report(token):
    """终端与工作台共用同一份脱敏结果。"""
    try:
        rates = entitlements(token)
    except PriceError as error:
        return {"rates": {}, "reason": str(error)}
    if not rates:
        return {"rates": {}, "reason": "关键词服务记录重复，或开关、单价字段缺失或冲突。"}
    return {"rates": rates, "reason": "仅供参考，未锁定价格或扣分来源。"}


def _safe(value, token, limit=200):
    if (
        isinstance(value, str)
        and value.isprintable()
        and 0 < len(value) <= limit
        and token not in value
        and "://" not in value
        and "<" not in value
        and ">" not in value
    ):
        return value.strip()
    return ""


def _item(row, rank, kind, token):
    if not isinstance(row, dict):
        return None
    law = kind == "law"
    title = _safe(row.get("law_title" if law else "title"), token)
    if not title:
        return None
    item = {"kind": kind, "rank": rank, "title": title}
    citation = row.get("citation")
    url = citation.get("url") if isinstance(citation, dict) else None
    if isinstance(url, str) and token not in url:
        match = _LINK.fullmatch(url)
        if match and (match[1] in ("chl", "lar")) == law and row.get("gid", match[2]) == match[2]:
            item["url"] = url
    keys = (
        {
            "number": "document_no",
            "authority": "issue_department",
            "published": "issue_date",
            "effective": "implement_date",
            "position": "article_label",
        }
        if law
        else {"number": "case_number", "authority": "court", "published": "last_instance_date"}
    )
    for field, key in keys.items():
        value = row.get(key)
        if field == "authority" and isinstance(value, list) and all(_safe(x, token) for x in value):
            value = "、".join(value)
        value = _safe(value, token, 120)
        if not value:
            continue
        if field in ("effective", "published"):
            try:
                value = date.fromisoformat(value).isoformat()
            except ValueError:
                continue
        item[field] = value
    return item


def invoke(token, prepared):
    """只返回受限的候选题录。成功或空结果都不证明实际扣分。"""
    try:
        tool = prepared["tool"]
        kind = next((k for k, v in TOOLS.items() if v == tool), None)
        query = prepared["arguments"]["fulltext"]
        if not kind or prepared != prepare(kind, query):
            return {"status": "denied", "items": []}
    except (TypeError, KeyError, ValueError):
        return {"status": "denied", "items": []}
    try:
        status, data = _call(token, tool, {"fulltext": query})
        if status != "success":
            return {"status": status, "items": []}
        rows = data.get("items")
        total = data.get("total_count")
        if not isinstance(rows, list) or type(total) is not int or total < len(rows):
            return {"status": "unknown", "items": []}
        more = data.get("has_more") is not False or bool(data.get("next_cursor"))
        if not rows and total == 0 and not more:
            return {"status": "empty", "items": []}
        items = []
        for i, row in enumerate(rows[:50], 1):
            entry = _item(row, i, kind, token)
            if entry:
                items.append(entry)
        partial = more or total != len(items) or any("url" not in x for x in items)
        return {"status": "partial" if partial else "success", "items": items}
    except _ERRORS:
        return {"status": "unknown", "items": []}
