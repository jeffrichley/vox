import json
from pathlib import Path

from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.cli import app
from vox.connection import Endpoint


def test_status_json_reports_state_with_protocol_1(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = cli.invoke(app, ["status", "--json"])
    assert result.exit_code == 0
    reply = json.loads(result.output)
    assert reply["protocol"] == 1
    assert reply["ok"] is True
    assert reply["muted"] is False
    assert reply["pending_questions"] == 0
    assert reply["mic"] == "idle"


def test_status_uses_the_injected_clock(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.clock.advance(90)
    reply = json.loads(cli.invoke(app, ["status", "--json"]).output)
    assert reply["uptime_seconds"] == 90


def test_status_without_json_prints_a_summary(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = cli.invoke(app, ["status"])
    assert result.exit_code == 0
    assert "running" in result.output


def test_status_with_no_daemon_fails_daemon_not_running_json(cli: CliRunner) -> None:
    result = cli.invoke(app, ["status", "--json"])
    assert result.exit_code != 0
    reply = json.loads(result.output)
    assert reply["protocol"] == 1
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "daemon_not_running"
    assert "vox daemon" in reply["error"]["message"]


def test_status_with_no_daemon_fails_without_json_too(cli: CliRunner) -> None:
    result = cli.invoke(app, ["status"])
    assert result.exit_code != 0
    assert "vox daemon" in result.output


def test_a_second_daemon_refuses_to_start(cli: CliRunner, daemon: DaemonThread) -> None:
    result = cli.invoke(app, ["daemon"])
    assert result.exit_code != 0
    assert "already running" in result.output


def test_a_stale_endpoint_does_not_block_a_new_daemon(
    cli: CliRunner, vox_home: Path, fakes: FakeEngine
) -> None:
    Endpoint.for_home(vox_home).path.write_text("1")
    running = DaemonThread(vox_home, fakes)
    running.start()
    try:
        assert cli.invoke(app, ["status", "--json"]).exit_code == 0
    finally:
        running.stop()
