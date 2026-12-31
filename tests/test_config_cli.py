import json
import logging
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

import vox.cli
from tests.helpers import DaemonThread, ok
from vox.cli import app


def config_file(vox_home: Path) -> Path:
    return vox_home / "config" / "config.toml"


def test_list_json_shows_every_default(cli: CliRunner, daemon: DaemonThread) -> None:
    reply = ok(cli, "config", "list")
    assert reply["protocol"] == 1
    assert reply["settings"]["speaking.voice"] == "anna"
    assert reply["settings"]["inbox.message_lifetime_days"] == 7
    assert reply["error"] is None


def test_list_without_json_prints_keys_and_restart_note(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = cli.invoke(app, ["config", "list"])
    assert result.exit_code == 0
    assert "speaking.voice" in result.output
    assert "restart" in result.output


def test_get_and_set_round_trip_through_the_daemon(
    cli: CliRunner, daemon: DaemonThread, vox_home: Path
) -> None:
    assert ok(cli, "config", "set", "speaking.voice", "alba")["value"] == "alba"
    assert ok(cli, "config", "get", "speaking.voice")["value"] == "alba"
    assert 'voice = "alba"' in config_file(vox_home).read_text()
    assert daemon.daemon.settings.current.speaking.voice == "alba"


def test_set_parses_booleans_and_numbers(cli: CliRunner, daemon: DaemonThread) -> None:
    ok(cli, "config", "set", "speaking.enabled", "false")
    ok(cli, "config", "set", "inbox.waiting_call_seconds", "40")
    assert daemon.daemon.settings.current.speaking.enabled is False
    assert daemon.daemon.settings.current.inbox.waiting_call_seconds == 40


def test_plain_get_and_set_print_the_value(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    assert cli.invoke(app, ["config", "set", "speaking.voice", "alba"]).exit_code == 0
    result = cli.invoke(app, ["config", "get", "speaking.voice"])
    assert "alba" in result.output


def test_set_of_unknown_key_refuses_with_its_kind(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = cli.invoke(app, ["config", "set", "speaking.nope", "1", "--json"])
    assert result.exit_code != 0
    assert json.loads(result.output)["error"]["kind"] == "unknown_setting"


def test_set_of_bad_value_refuses_with_its_kind(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = cli.invoke(
        app, ["config", "set", "inbox.waiting_call_seconds", "x", "--json"]
    )
    assert result.exit_code != 0
    assert json.loads(result.output)["error"]["kind"] == "invalid_setting"


def test_get_of_unknown_key_refuses(cli: CliRunner, daemon: DaemonThread) -> None:
    result = cli.invoke(app, ["config", "get", "nope.nope", "--json"])
    assert json.loads(result.output)["error"]["kind"] == "unknown_setting"


def test_restart_only_set_says_takes_effect_on_restart(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    reply = ok(cli, "config", "set", "engine.speech_model", "big")
    assert reply["restart_only"] is True
    assert reply["message"] == "takes effect on restart"
    assert ok(cli, "config", "list")["pending_restart"] == ["engine.speech_model"]
    plain = cli.invoke(app, ["config", "set", "daemon.socket", "x"])
    assert "restart" in plain.output


def test_set_logs_who_with_the_cli(
    cli: CliRunner, daemon: DaemonThread, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="vox.settings"):
        ok(cli, "config", "set", "speaking.voice", "alba")
    assert "by cli" in caplog.text


def test_agent_name_in_set_is_logged_as_who(
    cli: CliRunner, daemon: DaemonThread, caplog: pytest.LogCaptureFixture
) -> None:
    from vox import client

    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    with caplog.at_level(logging.INFO, logger="vox.settings"):
        client.call(
            "config_set",
            {"key": "speaking.voice", "value": "alba", "who": "agent Travel"},
        )
    assert "agent Travel" in caplog.text


def test_hand_edit_is_picked_up_live(
    cli: CliRunner, daemon: DaemonThread, vox_home: Path
) -> None:
    config_file(vox_home).write_text('version = 1\n[speaking]\nvoice = "bob"\n')
    deadline = time.monotonic() + 5
    while daemon.daemon.settings.current.speaking.voice != "bob":
        assert time.monotonic() < deadline, "hand edit never picked up"
        time.sleep(0.02)


def test_invalid_hand_edit_shows_in_status_and_keeps_last_good(
    cli: CliRunner, daemon: DaemonThread, vox_home: Path
) -> None:
    ok(cli, "config", "set", "speaking.voice", "alba")
    # saved in one step: `write_text` empties the file first, and the Daemon may read
    # that empty file, which is valid, as the last good one
    edited = vox_home / "edited.toml"
    edited.write_text("[[[")
    edited.replace(config_file(vox_home))
    status = ok(cli, "status")
    assert status["settings_error"]
    assert ok(cli, "config", "get", "speaking.voice")["value"] == "alba"
    plain = cli.invoke(app, ["status"])
    assert "Settings error" in plain.output
    refused = cli.invoke(app, ["config", "set", "speaking.voice", "x", "--json"])
    assert json.loads(refused.output)["error"]["kind"] == "settings_invalid"


def test_status_shows_warnings_for_unknown_keys(
    cli: CliRunner, daemon: DaemonThread, vox_home: Path
) -> None:
    config_file(vox_home).write_text("version = 2\nshiny = 1\n")
    status = ok(cli, "status")
    assert status["settings_error"] is None
    assert any("shiny" in w for w in status["settings_warnings"])
    assert "Settings warning" in cli.invoke(app, ["status"]).output


def test_edit_opens_the_file_then_reports_an_invalid_result(
    cli: CliRunner,
    daemon: DaemonThread,
    vox_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    def fake_editor(path: str) -> None:
        opened.append(path)
        Path(path).write_text("[[[")

    monkeypatch.setattr(vox.cli, "launch_editor", fake_editor)
    result = cli.invoke(app, ["config", "edit"])
    assert opened == [str(config_file(vox_home))]
    assert result.exit_code != 0
    assert "Settings error" in result.output


def test_edit_with_a_good_result_exits_zero_and_applies(
    cli: CliRunner,
    daemon: DaemonThread,
    vox_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        vox.cli,
        "launch_editor",
        lambda path: Path(path).write_text('version = 1\n[speaking]\nvoice = "z"\n'),
    )
    assert cli.invoke(app, ["config", "edit", "--json"]).exit_code == 0
    assert ok(cli, "config", "get", "speaking.voice")["value"] == "z"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell quoting")
def test_launch_editor_runs_the_configured_editor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "c.toml"
    script = tmp_path / "ed.py"
    script.write_text("import sys, pathlib; pathlib.Path(sys.argv[1]).write_text('x')")
    monkeypatch.setenv("VISUAL", "")
    monkeypatch.setenv("EDITOR", f'"{sys.executable}" "{script}"')
    vox.cli.launch_editor(str(target))
    assert target.read_text() == "x"


def test_config_with_no_daemon_fails_daemon_not_running(cli: CliRunner) -> None:
    result = cli.invoke(app, ["config", "list", "--json"])
    assert json.loads(result.output)["error"]["kind"] == "daemon_not_running"


@pytest.mark.parametrize(
    ("op", "args", "missing"),
    [
        ("config_get", {}, "key"),
        ("config_set", {"value": "x"}, "key"),
        ("config_set", {"key": "speaking.voice"}, "value"),
    ],
)
def test_a_request_without_its_key_or_value_is_invalid_and_names_it(
    daemon: DaemonThread, op: str, args: dict[str, str], missing: str
) -> None:
    from vox import client
    from vox.protocol import ErrorKind, ProtocolError

    with pytest.raises(ProtocolError) as refused:
        client.call(op, args)
    assert refused.value.kind == ErrorKind.INVALID_REQUEST
    assert f"`{missing}`" in refused.value.message
