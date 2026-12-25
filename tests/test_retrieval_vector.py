import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import pytest
from caseaxis import retrieval_vector as vector
from caseaxis.retrieval_vector import Store, embed


@pytest.fixture
def start_service(tmp_path, monkeypatch):
    monkeypatch.setattr(vector, "ROOT", tmp_path)
    monkeypatch.setattr(vector, "_next_start", 0)
    (tmp_path / ".local").mkdir()
    (tmp_path / ".local/retrieval.key").touch()
    start = Mock()
    monkeypatch.setattr(vector.subprocess, "run", start)
    return start


def test_concurrent_index_recovery(start_service):
    gate = Barrier(2)

    def build(_):
        store = Store("isolated")

        def attempt(path):
            assert path == "collections/has"
            if store.call.call_count == 1:
                gate.wait(timeout=5)
                raise ConnectionRefusedError()
            return {"has": True}

        store.call = Mock(side_effect=attempt)
        store.ensure()
        assert store.call.call_count == 2

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(build, range(2)))
    start_service.assert_called_once()
    assert start_service.call_args.args[0][-2:] == [
        str(vector.ROOT / "scripts/retrieval.ps1"), "up"
    ]
    assert start_service.call_args.kwargs["check"]


def test_no_replay_or_start_on_query_or_application_error(start_service):
    store = Store("isolated")
    store.call = Mock(side_effect=ConnectionRefusedError())
    with pytest.raises(ConnectionRefusedError):
        store.search([], ["key"])
    store.call = Mock(side_effect=ValueError("VECTOR_UNAVAILABLE"))
    with pytest.raises(ValueError):
        store.ensure()
    store.call.assert_called_once_with("collections/has")
    start_service.assert_not_called()


def test_recovery_failure_cooldown_and_missing_config(start_service, monkeypatch):
    store = Store("isolated")
    store.call = Mock(side_effect=ConnectionRefusedError())
    start_service.side_effect = subprocess.TimeoutExpired("compose", 180)
    with pytest.raises(subprocess.TimeoutExpired):
        store.ensure()
    with pytest.raises(ConnectionRefusedError):
        store.ensure()
    assert store.call.call_count == 3
    start_service.assert_called_once()
    monkeypatch.setattr(vector, "_next_start", 0)
    monkeypatch.setattr(vector, "ROOT", vector.ROOT / "unconfigured")
    with pytest.raises(OSError, match="not configured"):
        store.ensure()
    start_service.assert_called_once()


def test_local_vector(request):
    if not request.config.getoption("--live") or not os.getenv(
        "CASEAXIS_TEST_RETRIEVAL"
    ):
        pytest.skip("显式启用独立 Milvus 与本地模型联验")
    store = Store("caseaxis_test_" + uuid4().hex)
    store.ensure()
    try:
        version, v = embed(
            [
                "借款是否已经交付",
                "收到了出借人转来的钱",
                "明天准备开会",
                "借款是否已经交付",
            ]
        )
        assert version
        store.put(["yes", "other", "denied"], v[1:])
        assert store.existing(["yes", "other", "missing"]) == {"yes", "other"}
        scores = store.search(v[0], ["yes", "other"])
        assert "denied" not in scores and scores["yes"] > scores.get("other", 0)
        store.remove(["yes"])
        with pytest.raises(ValueError):
            store.search(v[0], ["yes"])
    finally:
        store.call("collections/drop")
