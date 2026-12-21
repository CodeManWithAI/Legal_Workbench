"""独立本地网关只接受单租约、单一原始内容和零外部预算。"""

import base64
import hashlib
import time
from uuid import uuid4

import pytest

from gateway import local_parsing as gate


def sealed(ext="txt"):
    data = "还款45万元".encode()
    meta = {
        "purpose": "PARSING",
        "lease": str(uuid4()),
        "source": str(uuid4()),
        "level": "L3",
        "ext": ext,
        "part": "probe",
        "budget": "0",
        "local_only": True,
        "expires": time.time() + 45,
        "digest": hashlib.sha256(data).hexdigest(),
    }
    payload = {
        "ext": ext,
        "data": base64.b64encode(data).decode(),
        "part": "probe",
        "attachments": [],
    }
    return meta, payload


@pytest.mark.parametrize("ext, folder", [("txt", "document-parser"), ("wav", "media-parser")])
def test_fixed_executable(ext, folder):
    assert gate.check(*sealed(ext)) == gate.APPS / folder / "run.py"


@pytest.mark.parametrize(
    "change",
    [
        {"purpose": "SAMPLE"},
        {"expires": 0},
        {"budget": None},
        {"budget": "1"},
        {"digest": "x"},
        {"level": "unknown"},
        {"model": "external"},
        {"local_only": False},
        {"lease": "stale"},
        {"part": "other"},
        {"ext": "pdf"},
    ],
)
def test_wrong_scope(change):
    meta, payload = sealed()
    with pytest.raises(ValueError):
        gate.check(meta | change, payload)


def test_no_implicit_limits_or_outbound():
    meta, payload = sealed()
    for field in list(meta):
        with pytest.raises(ValueError):
            gate.check({k: v for k, v in meta.items() if k != field}, payload)
    for change in (
        {"url": "https://example.invalid"},
        {"data": ""},
        {"attachments": ["invalid"]},
    ):
        with pytest.raises(ValueError):
            gate.check(meta, payload | change)
    for event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"):
        with pytest.raises(PermissionError):
            gate.offline(event, ())
