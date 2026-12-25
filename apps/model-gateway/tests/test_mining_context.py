import pytest

import mining_context as context


class Encoder:
    def __init__(self, drift=False):
        self.calls = []
        self.drift = drift

    def embed(self, texts, expected_version):
        self.calls.append((len(texts), expected_version))
        return {
            "version": "changed" if self.drift and expected_version else "v1",
            "vectors": [[float(t == "甲"), float(t == "乙")] for t in texts],
            "segments": [{"source": i} for i in range(len(texts))],
        }


def test_cross_batch_and_single_tail(monkeypatch):
    encoder = Encoder()
    monkeypatch.setattr(context, "get_engine", lambda: encoder)
    monkeypatch.setattr(context, "DIMENSION", 2)
    reply = context.related(["甲"] + ["乙"] * 255 + ["甲"], [0] * 256 + [1])
    assert encoder.calls == [(128, None), (128, "v1"), (1, "v1")]
    assert reply == {"version": "v1", "count": 257, "links": [[0, 256], [256, 0]]}


def test_reject_changed_model(monkeypatch):
    monkeypatch.setattr(context, "get_engine", lambda: Encoder(drift=True))
    monkeypatch.setattr(context, "DIMENSION", 2)
    with pytest.raises(ValueError, match="MODEL_VERSION_CHANGED"):
        context.related(["甲"] * 129, [0] * 128 + [1])


def test_progress_is_verified_batch_count(monkeypatch):
    encoder = Encoder()
    monkeypatch.setattr(context, "get_engine", lambda: encoder)
    monkeypatch.setattr(context, "DIMENSION", 2)
    done = []
    result = context.related(["甲"] + ["乙"] * 32 + ["甲"], list(range(34)), done.append)
    assert done == [16, 32, 34]
    assert [0, 33] in result["links"]
