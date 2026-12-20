"""无外网探测测试，包含带锁的内存额度替身。业务侧另外测持久化和幂等。"""

import io
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from gateway import pricing, probe_worker, providers, transport
from gateway.policy import BATCH_LIMIT, PROBE_CAPABILITIES, PROBE_CONFIRM, ROUTES, Refused
from gateway.probe import APPROVAL, diagnostics, probe, resume_asr

KEY = "unit-test-secret"


class Ledger:
    def __init__(self):
        self.lock = threading.Lock()
        self.occupied = {}
        self.held = Decimal(0)
        self.entries = {}
        self.pending = {}

    def reserve(self, model, capability, upper):
        with self.lock:
            if model in self.occupied or len(self.occupied) >= 6 or upper + self.held > BATCH_LIMIT:
                raise ValueError("DENIED")
            token = str(uuid4())
            self.held += upper
            self.occupied[model] = token
            return token

    def checkpoint(self, call_id, task_id):
        self.pending[call_id] = task_id

    def can_resume(self, call_id, task_id):
        return call_id in self.pending and self.pending[call_id] == task_id

    def settle(self, call_id, result):
        self.entries[call_id] = result
        if result["cost"] is not None:
            self.pending.pop(call_id, None)


def answer(cap):
    if cap == "rerank":
        return {
            "request_id": "rank-1",
            "output": {
                "results": [
                    {"index": 0, "relevance_score": 0.95},
                    {"index": 2, "relevance_score": 0.75},
                    {"index": 1, "relevance_score": 0.7},
                ]
            },
            "usage": {"total_tokens": 30},
        }
    return {
        "id": "request-1",
        "model": ROUTES[cap].model,
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "4268" if cap == "ocr" else "42",
                },
            }
        ],
        "usage": {
            "prompt_tokens": 18,
            "completion_tokens": 2,
            "total_tokens": 20,
            "prompt_tokens_details": {"cached_tokens": 2},
        },
    }


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    # 禁止测试读取本机配置、使用本机密钥或经任何 HTTP 意外触网。
    settings = {f"MODEL_{name.upper()}": route.model for name, route in ROUTES.items()}
    for vendor, bases in providers.BASES.items():
        settings[vendor + "_BASE_URL"] = bases[0]
        settings[vendor + "_API_KEY"] = KEY
    monkeypatch.setattr(providers, "dotenv_values", lambda *args, **kwargs: settings)
    monkeypatch.setattr(pricing, "_today", lambda: pricing.RATE_DAY)
    monkeypatch.setattr(transport, "HTTPSConnection", lambda *a, **kw: pytest.fail("network"))
    monkeypatch.setattr(transport, "sleep", lambda seconds: None)
    return settings


def test_diagnostics_never_send_and_hide_secrets(isolate):
    info = diagnostics()
    assert len(info) == 8
    assert all(item["protocol"] == "ok" for item in info.values())
    assert all(info[cap]["cloud"] == "not_tested" for cap in PROBE_CAPABILITIES)
    assert KEY not in json.dumps(info)
    assert KEY not in repr(providers.resolve("L0"))
    isolate.pop("ZAI_API_KEY")
    assert diagnostics()["L1"]["missing"] == ["ZAI_API_KEY"]


def test_no_approval_no_send_and_no_extra_flash():
    ledger = Ledger()
    assert probe("L0", ledger)["status"] == "blocked"
    for cap in ("L2", "embedding"):
        assert probe(cap, ledger, approval=APPROVAL)["error_code"] == "NOT_APPROVED"
    assert ledger.held == 0


def test_provider_echo_of_key_as_request_id_is_blocked(monkeypatch):
    raw = answer("L0")
    raw["id"] = "echo-" + KEY
    monkeypatch.setattr(transport, "request", lambda *a, **kw: raw)
    result = probe("L0", Ledger(), approval=APPROVAL)
    assert result["error_code"] == "INVALID_RECEIPT_ID" and result["status"] == "pending"
    assert KEY not in json.dumps(result)


@pytest.mark.parametrize("approval", ["", PROBE_CONFIRM])
def test_one_shot_pipe_worker(monkeypatch, capsys, approval):
    sent = []
    call_id = str(uuid4())

    def respond(*args, **kwargs):
        sent.append(1)
        return answer("L0")

    monkeypatch.setattr(transport, "request", respond)
    commands = [["probe", "L0", approval, None], ["accepted", call_id], ["accepted", None]]
    monkeypatch.setattr(
        sys, "stdin", io.StringIO("".join(json.dumps(line) + "\n" for line in commands))
    )
    code = probe_worker.main()
    output = capsys.readouterr()
    assert not output.err and KEY not in output.out
    if not approval:
        assert code == 2 and not output.out and not sent
        return
    reserve, settle, done = (json.loads(line) for line in output.out.splitlines())
    assert code == 0 and sent == [1]
    assert reserve == ["reserve", ROUTES["L0"].model, "L0", str(pricing.reserve_cny("L0"))]
    assert settle == ["settle", call_id, done[1]] and done[1]["status"] == "ok"
    assert done[0] == "done" and done[1]["call_id"] == call_id


def test_recheck_final_bytes_just_before_transport(monkeypatch):
    sample = providers.sample("L0")
    samples = iter([sample + b" additional user material", sample])
    monkeypatch.setattr(providers, "sample", lambda *a, **kw: next(samples))
    result = probe("L0", Ledger(), approval=APPROVAL)
    assert result["error_code"] == "UNREGISTERED_CONTENT" and result["status"] == "blocked"
    assert Decimal(result["cost"]) == 0


@pytest.mark.parametrize(
    "key,value",
    [
        ("DEEPSEEK_API_KEY", ""),
        ("MODEL_L0", "other-model"),
        ("DEEPSEEK_BASE_URL", "https://api.deepseek.com@invalid.local"),
        ("DEEPSEEK_BASE_URL", "https://invalid.local"),
        ("DEEPSEEK_BASE_URL", "http://api.deepseek.com"),
    ],
)
def test_invalid_config(isolate, key, value):
    isolate[key] = value
    ledger = Ledger()
    result = probe("L0", ledger, approval=APPROVAL)
    assert result["missing"] == [key] and result["status"] == "blocked"
    assert ledger.held == 0 and KEY not in json.dumps(result)


def test_invalid_or_closed_rate(monkeypatch):
    upper = sum(pricing.reserve_cny(cap) for cap in PROBE_CAPABILITIES)
    assert 0 < upper <= Decimal("0.10")
    with pytest.raises(Refused):
        pricing.reserve_cny("other")
    monkeypatch.setattr(pricing, "_today", lambda: pricing.RATE_DAY + timedelta(days=1))
    ledger = Ledger()
    assert probe("L1", ledger, approval=APPROVAL)["error_code"] == "RATE_REVIEW_REQUIRED"
    assert ledger.held == 0


@pytest.mark.parametrize("cap", ["L0", "L1", "L3", "ocr", "rerank"])
def test_single_attempt_valid(monkeypatch, cap):
    sent = []

    def send(url, **options):
        sent.append(url)
        assert options["key"] == KEY
        payload = json.loads(options["body"])
        assert payload["model"] == ROUTES[cap].model
        if cap == "rerank":
            assert url.endswith("/text-rerank/text-rerank")
            assert len(payload["input"]["documents"]) == 3
        else:
            assert url.endswith("/chat/completions")
            assert 0 < payload["max_tokens"] <= 128
        return answer(cap)

    monkeypatch.setattr(transport, "request", send)
    ledger = Ledger()
    result = probe(cap, ledger, approval=APPROVAL)
    assert len(sent) == 1
    assert result["status"] == "ok" and result["outcome"] == "cloud"
    assert result["model"] == ROUTES[cap].model
    assert Decimal(result["cost"]) <= ledger.held
    assert result["currency"] == ("USD" if cap in ("L1", "L3") else "CNY")
    assert ledger.entries[result["call_id"]] == result
    assert KEY not in json.dumps(result)
    if cap == "rerank":
        assert result["usage"]["documents"] == 3
    elif cap == "ocr":
        assert result["usage"]["pages"] == 1
    else:
        assert result["usage"]["cached_tokens"] == 2


def test_inflight_competition_and_pending(monkeypatch):
    sent = []

    def timeout(*a, **k):
        sent.append(1)
        raise TimeoutError(KEY)

    monkeypatch.setattr(transport, "request", timeout)
    ledger = Ledger()
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: probe("L0", ledger, approval=APPROVAL), range(12)))
    assert sum(item["status"] == "pending" for item in results) == 1
    assert sum(item["status"] == "blocked" for item in results) == 11
    assert len(sent) == 1
    assert [entry["cost"] for entry in ledger.entries.values()] == [None]
    assert KEY not in json.dumps(results)
    ledger.held = Decimal("0.099999")
    assert probe("L3", ledger, approval=APPROVAL)["status"] == "blocked"
    assert len(sent) == 1


@pytest.mark.parametrize(
    "malformed", ["repeat_index", "bad_score", "bad_content", "tool", "wrong_model"]
)
def test_invalid_result_with_known_cost(monkeypatch, malformed):
    cap = "rerank" if malformed in ("repeat_index", "bad_score") else "L0"
    raw = answer(cap)
    if malformed == "repeat_index":
        raw["output"]["results"][0]["index"] = 1
    elif malformed == "bad_score":
        raw["output"]["results"][1]["relevance_score"] = float("nan")
    elif malformed == "bad_content":
        raw["choices"][0]["message"]["content"] = KEY
    elif malformed == "tool":
        raw["choices"][0]["message"]["tool_calls"] = [KEY]
    else:
        raw["model"] = KEY
    monkeypatch.setattr(transport, "request", lambda *a, **kw: raw)
    item = probe(cap, Ledger(), approval=APPROVAL)
    assert item["status"] == "failed" and Decimal(item["cost"]) > 0
    assert KEY not in json.dumps(item)


def test_unknown_usage_and_failed_receipt(monkeypatch):
    raw = answer("L1")
    raw["usage"]["prompt_tokens"] = KEY
    monkeypatch.setattr(transport, "request", lambda *a, **kw: raw)
    item = probe("L1", Ledger(), approval=APPROVAL)
    assert item["cost"] is None and item["status"] == "pending"
    assert KEY not in json.dumps(item)
    ledger = Ledger()

    def broken(*args):
        raise OSError(KEY)

    ledger.settle = broken
    raw["usage"]["prompt_tokens"] = 18
    item = probe("L1", ledger, approval=APPROVAL)
    assert item["error_code"] == "LEDGER_PENDING" and item["call_id"]
    assert KEY not in json.dumps(item)
    assert probe("L1", ledger, approval=APPROVAL)["status"] == "blocked"


UPLOAD = "https://dashscope-file-test.oss-cn-beijing.aliyuncs.com"
OUTPUT = "https://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/test.json?Signature=private"


def audio_policy():
    return {
        "data": {
            "upload_dir": "dashscope-instant/unit/2026-12-20/a",
            "upload_host": UPLOAD,
            "x_oss_object_acl": "private",
            "x_oss_forbid_overwrite": "true",
            "signature": "hidden",
            "policy": "private",
            "oss_access_key_id": "tmp",
        }
    }


def test_asr_private_upload_checkpoint_then_resume(monkeypatch):
    sent = []
    poll = []
    ledger = Ledger()

    def send(url, **options):
        sent.append(url)
        if "getPolicy" in url:
            return audio_policy()
        if url == UPLOAD:
            assert "key" not in options and b"RIFF" in options["body"]
            assert KEY.encode() not in options["body"]
            return {}
        if url.endswith("/transcription"):
            assert options["asynchronous"] and b"oss://dashscope-instant/" in options["body"]
            assert b"Signature" not in options["body"]
            return {"request_id": "r", "output": {"task_id": "task-1", "task_status": "PENDING"}}
        if url.endswith("/tasks/task-1"):
            assert "body" not in options
            poll.append(url)
            if len(poll) == 1:
                assert "task-1" in ledger.pending.values()
                raise TimeoutError
            if len(poll) == 2:
                return {"output": {"task_id": "task-1", "task_status": "RUNNING"}}
            return {
                "usage": {"duration": 4},
                "output": {
                    "task_id": "task-1",
                    "task_status": "SUCCEEDED",
                    "results": [{"subtask_status": "SUCCEEDED", "transcription_url": OUTPUT}],
                },
            }
        assert url == OUTPUT and "key" not in options
        return {
            "transcripts": [
                {"text": "今天星期三", "sentences": [{"begin_time": 0, "end_time": 1000}]}
            ]
        }

    monkeypatch.setattr(transport, "request", send)
    item = probe("asr", ledger, approval=APPROVAL)
    assert item["cost"] is None and item["provider_task_id"] == "task-1"
    assert item["status"] == "pending"
    assert probe("asr", ledger, approval=APPROVAL)["status"] == "blocked"
    old = item["call_id"]
    assert resume_asr(old, "other", ledger, approval=APPROVAL)["status"] == "blocked"
    item = resume_asr(old, "task-1", ledger, approval=APPROVAL)
    assert item["status"] == "ok"
    assert item["usage"]["seconds"] == 4 and Decimal(item["cost"]) == Decimal("0.000320")
    assert item["call_id"] == old and item["poll_count"] == 2
    assert sum(url.endswith("/transcription") for url in sent) == 1
    assert KEY not in json.dumps(item) and "Signature" not in json.dumps(item)
    assert resume_asr(old, "task-1", ledger, approval=APPROVAL)["status"] == "blocked"


@pytest.mark.parametrize(
    "field,value",
    [
        ("upload_host", "https://example.com"),
        ("upload_dir", "../user/home"),
        ("x_oss_object_acl", "public-read"),
        ("x_oss_forbid_overwrite", "false"),
    ],
)
def test_asr_untrusted_upload_rejected(monkeypatch, field, value):
    def policy(url, **kwargs):
        assert "getPolicy" in url
        result = audio_policy()
        result["data"][field] = value
        return result

    monkeypatch.setattr(transport, "request", policy)
    item = probe("asr", Ledger(), approval=APPROVAL)
    assert item["status"] == "blocked" and Decimal(item["cost"]) == 0


def test_transport_does_not_resend_or_follow_redirect(monkeypatch):
    calls = []

    class Fake:
        def __init__(self, host, timeout):
            assert host == "api.deepseek.com"

        def request(self, method, path, body, headers):
            calls.append((method, path))

        def getresponse(self):
            stream = io.BytesIO()
            stream.status = 307
            return stream

        def close(self):
            pass

    monkeypatch.setattr(transport, "HTTPSConnection", Fake)
    result = probe("L0", Ledger(), approval=APPROVAL)
    assert result["error_code"] == "REDIRECT"
    assert calls == [("POST", "/chat/completions")]
    with pytest.raises(Refused):
        transport.request("https://example.org/redirect", key=KEY, deadline=9999999)


def test_asr_resume_signed_download_keeps_get_headers_and_query(monkeypatch):
    """按原号恢复，轮询带鉴权，OSS 签名 GET 不能附加实体头或供应商凭据。"""
    ledger = Ledger()
    call = ledger.reserve(ROUTES["asr"].model, "asr", pricing.reserve_cny("asr"))
    ledger.checkpoint(call, "task-1")
    requests = []
    signed = OUTPUT + "%2Ffile%2Bdata%3D&Expires=100"
    responses = iter(
        [
            {
                "output": {
                    "task_id": "task-1",
                    "task_status": "SUCCEEDED",
                    "results": [{"subtask_status": "SUCCEEDED", "transcription_url": signed}],
                },
                "usage": {"duration": 4},
            },
            {
                "transcripts": [
                    {"text": "星期三", "sentences": [{"begin_time": 0, "end_time": 1000}]}
                ]
            },
        ]
    )

    class Fake:
        def __init__(self, host, timeout):
            self.host = host

        def request(self, method, path, body, headers):
            requests.append((self.host, method, path, body, headers))

        def getresponse(self):
            stream = io.BytesIO(json.dumps(next(responses)).encode())
            stream.status = 200
            return stream

        def close(self):
            pass

    monkeypatch.setattr(transport, "HTTPSConnection", Fake)
    result = resume_asr(call, "task-1", ledger, approval=APPROVAL)
    assert result["status"] == "ok" and result["call_id"] == call
    status, download = requests
    assert status[:3] == ("dashscope.aliyuncs.com", "GET", "/api/v1/tasks/task-1")
    assert status[4]["Authorization"] == "Bearer " + KEY
    assert download[1] == "GET" and "https://" + download[0] + download[2] == signed
    assert "Authorization" not in download[4]
    for _, _, _, body, headers in requests:
        assert body is None
        assert "Content-Type" not in headers and "Content-Length" not in headers
    assert KEY not in json.dumps(result) and "Signature" not in json.dumps(result)
