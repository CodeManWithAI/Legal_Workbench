import socket
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from scripts import setup


@pytest.fixture
def private_tmp():
    with TemporaryDirectory(dir=setup.ROOT / ".local") as folder:
        yield Path(folder)


def test_precheck(private_tmp, monkeypatch):
    tmp_path = private_tmp
    config = tmp_path / "test.env"
    monkeypatch.setattr(setup, "ENV", config)
    monkeypatch.setattr(setup, "HOME", tmp_path)
    with pytest.raises(SystemExit, match="PG_PASSWORD"):
        setup.check(config, tmp_path)
    setup.generate()
    initial = config.read_text()
    setup.generate()
    assert config.read_text() == initial
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            config.write_text(
                initial.replace("WEB_PORT=17443", f"WEB_PORT={port}").replace(
                    "API_PORT=18080", f"API_PORT={other.getsockname()[1]}"
                )
            )
        with pytest.raises(SystemExit, match=str(port)):
            setup.check(config, tmp_path)
    import ssl

    monkeypatch.setattr(ssl, "enum_certificates", lambda _: [], raising=False)
    monkeypatch.setattr(setup.sys, "platform", "win32")
    with pytest.raises(SystemExit, match="不受信任") as failure:
        setup.check(config, tmp_path, services=True)
    assert not any(
        line.split("=")[1] in str(failure.value)
        for line in initial.splitlines()
        if "_PORT" not in line
    )
