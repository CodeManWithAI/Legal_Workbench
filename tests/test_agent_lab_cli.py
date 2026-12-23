"""仅验证本地演练命令边界。禁止连实际服务或修改现有账户。"""

import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import agent_lab as lab


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    root = tmp_path / "AxisLab"
    local = root / ".local"
    local.mkdir(parents=True)
    (root / ".git").touch()
    for file, ai in (("caseaxis.env", False), ("ai-agent.env", True)):
        (local / file).write_text(
            "".join(
                f"{k}={v}\n" for k, v in lab.PORTS.items() if k.startswith("AI_") == ai
            ),
            encoding="ascii",
        )
    for f in ("localhost.key", "localhost.cer"):
        (local / f).touch()
    monkeypatch.setattr(lab, "ROOT", root)
    monkeypatch.setattr(lab, "LOCAL", local)
    monkeypatch.setattr(lab, "HEARTBEAT", local / "agent-web.ready")
    monkeypatch.setattr(lab, "STOP", local / "agent-web.stop")
    monkeypatch.setattr(lab, "compose", Mock(return_value="127.0.0.1:28432"))
    monkeypatch.setattr(lab, "occupied", Mock(return_value=False))
    monkeypatch.setattr(
        lab.subprocess, "Popen", Mock(side_effect=AssertionError("禁止真实启动"))
    )
    return root


def test_dedicated_configuration_only(sandbox):
    lab.guard(sandbox, sandbox, {})
    for env in (
        {"PG_PORT": "5432"},
        {"DOCKER_HOST": "tcp://remote"},
        {"DOCKER_CONTEXT": "other"},
    ):
        with pytest.raises(lab.LabError):
            lab.guard(sandbox, sandbox, env)
    with pytest.raises(lab.LabError):
        lab.guard(sandbox, sandbox.parent, {})
    (sandbox / ".local/ai-agent.env").write_text(
        "AI_BROKER_PORT=25673\nAI_BRIDGE_PORT=18183", encoding="ascii"
    )
    with pytest.raises(lab.LabError):
        lab.guard(sandbox, sandbox, {})


def test_web_uses_lab_database_and_both_dedicated_ports(sandbox, monkeypatch):
    children = [Mock(poll=Mock(return_value=None)) for _ in range(2)]
    services = Mock(return_value=nullcontext(children))
    wait_port = Mock()
    monkeypatch.setitem(
        sys.modules,
        "scripts.serve",
        SimpleNamespace(services=services, wait_port=wait_port),
    )
    monkeypatch.setattr(lab, "uuid4", lambda: SimpleNamespace(hex="current"))
    lab.STOP.write_text("previous", encoding="ascii")

    def stop_once(_):
        assert lab.web_status() == "current"
        assert lab.STOP.read_text(encoding="ascii") == "previous"
        lab.STOP.write_text("current", encoding="ascii")

    monkeypatch.setattr(lab.time, "sleep", stop_once)
    lab.serve()
    services.assert_called_once_with(db="caseaxis_test_agent_lab", api=18480, web=18443)
    wait_port.assert_called_once_with(18443, children[1])
    assert not lab.HEARTBEAT.exists() and not lab.STOP.exists()


def test_status_does_not_print_private_control_data(sandbox, capsys):
    stack = Mock()
    stack.status_of.return_value = {
        "slots": 2,
        "roles": {"SERVICE": 42, "GATEWAY": 43},
        "token": "private",
    }
    lab.compose.return_value = "postgres\nminio\nredis"
    lab.status(stack)
    out = capsys.readouterr().out
    assert "2/2" in out and "private" not in out
    stack.launch.assert_not_called()
    stack.shutdown.assert_not_called()
    lab.compose.assert_called_once_with("ps", "--status", "running", "--services")


@pytest.mark.parametrize(
    "argv",
    [
        ["start", "--slots", "5"],
        ["password", "--slots", "2"],
        ["stop", "--db", "caseaxis"],
    ],
)
def test_invalid_commands_fail_before_configuration(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["agent_lab", *argv])
    configure = Mock()
    monkeypatch.setattr(lab, "configure", configure)
    with pytest.raises(SystemExit):
        lab.main()
    configure.assert_not_called()


def test_already_running_keeps_slots_and_skips_docker(sandbox):
    stack = Mock()
    stack.status_of.return_value = {"slots": 8}
    lab.HEARTBEAT.write_text("current", encoding="ascii")
    lab.start(stack, None)
    with pytest.raises(lab.LabError):
        lab.start(stack, 2)
    stack.launch.assert_not_called()
    lab.compose.assert_not_called()


@pytest.mark.parametrize("port", [lab.API, lab.WEB, lab.BRIDGE])
def test_foreign_port_blocks_start_and_stop(sandbox, port):
    lab.occupied.side_effect = lambda p: p == port
    stack = Mock()
    stack.status_of.return_value = None
    with pytest.raises(lab.LabError):
        lab.start(stack, 2)
    with pytest.raises(lab.LabError):
        lab.stop(stack)
    lab.compose.assert_not_called()
    stack.launch.assert_not_called()
    stack.shutdown.assert_not_called()


def test_cold_start_and_stop_only_target_lab(sandbox, monkeypatch):
    stack = Mock()
    stack.status_of.return_value = None

    def launch(*args, **kwargs):
        assert args[0][1:] == ["-m", "scripts.agent_lab", "serve"]
        assert kwargs["cwd"] == sandbox
        lab.HEARTBEAT.write_text("test", encoding="ascii")
        return Mock(poll=Mock(return_value=None))

    monkeypatch.setattr(lab.subprocess, "Popen", launch)
    lab.compose.side_effect = lambda *args: {
        "ps": "postgres healthy\nredis healthy\nminio healthy",
        "port": "127.0.0.1:28432",
    }.get(args[0], "")
    lab.start(stack, None)
    lab.compose.assert_any_call("start", "postgres", "redis", "minio")
    stack.launch.assert_called_once_with(True, 2)

    def finish(_):
        assert lab.STOP.read_text(encoding="ascii") == "test"
        lab.HEARTBEAT.unlink()

    monkeypatch.setattr(lab.time, "sleep", finish)
    lab.stop(stack)
    stack.shutdown.assert_called_once_with(True)
    lab.compose.assert_called_with("stop", "postgres", "redis", "minio")


def test_unhealthy_lab_does_not_launch(sandbox, monkeypatch):
    stack = Mock()
    stack.status_of.return_value = None
    lab.compose.return_value = "postgres healthy\nredis healthy\nminio starting"
    monkeypatch.setattr(lab.time, "sleep", lambda _: None)
    with pytest.raises(lab.LabError, match="未全部就绪"):
        lab.start(stack, None)
    stack.launch.assert_not_called()


@pytest.mark.parametrize("existing", [True, False])
def test_only_interactive_enrollment_of_lead(sandbox, monkeypatch, capsys, existing):
    database = Mock()
    demo = SimpleNamespace(enroll=Mock(return_value=not existing), interactive=Mock())
    monkeypatch.setitem(
        sys.modules, "caseaxis.runtime", SimpleNamespace(database=database)
    )
    monkeypatch.setitem(sys.modules, "database.seeds.demo", demo)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with pytest.raises(lab.LabError):
        lab.password()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    lab.compose.return_value = "127.0.0.1:5432"
    with pytest.raises(lab.LabError):
        lab.password()
    database.assert_not_called()
    lab.compose.return_value = "127.0.0.1:28432"
    lab.password()
    database.assert_called_once_with("caseaxis_test_agent_lab", admin=True)
    demo.enroll.assert_called_once_with(database.return_value, "lead", demo.interactive)
    database.return_value.dispose.assert_called_once_with()
    assert ("保留原密码" if existing else "已设置") in capsys.readouterr().out
