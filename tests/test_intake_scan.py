import subprocess
from pathlib import Path

from caseaxis import inspection

from tests.intake_samples import samples


def test_scan_unavailable(monkeypatch):
    monkeypatch.setenv("ProgramFiles", str(Path("Z:/not-configured")))
    assert inspection.defender(Path("not-used")) == inspection.PENDING


def test_timeout(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("probe", 45)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert inspection.defender(Path("not-used")) == inspection.PENDING


def test_offline_check(request):
    import pytest

    if not request.config.getoption("--live"):
        pytest.skip("本机离线扫描随 verify 实测")
    for name, body in samples():
        result = inspection.scan(body, name)
        if result == inspection.PENDING:
            pytest.skip("真实安全检查不可用，原件回查受阻")
        assert result == ("ACCEPTED", None), result
