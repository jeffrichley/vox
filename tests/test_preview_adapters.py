import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.adapters import HARNESS_ADAPTERS
from vox.adapters.copilot import CopilotAdapter
from vox.adapters.cursor import CursorAdapter
from vox.cli import app
from vox.engine import Agent, InboxMessage

ADAPTERS = [CopilotAdapter, CursorAdapter]


def agent() -> Agent:
    return Agent(
        id="a1", name="vox", harness="x", session="s", folder="/f", tty=None, env={}
    )


def hook(cli: CliRunner, harness: str, event: str, payload: dict[str, Any]) -> Any:
    return cli.invoke(app, ["hook", harness, event], input=json.dumps(payload))


@pytest.mark.parametrize("make", ADAPTERS)
def test_adapter_is_wait_only_and_never_takes_a_push(make: Any) -> None:
    """Both preview adapters are wait_only and leave the message in the Inbox."""
    adapter = make()
    message = InboxMessage(id="m", kind="message", text="hi", time=datetime.now(UTC))
    assert adapter.wait_only
    assert not adapter.mid_turn
    assert adapter.deliver(agent(), message) is False


def test_copilot_wakes_idle_and_cursor_does_not() -> None:
    """A finished background shell wakes Copilot; an MCP call can't wake Cursor."""
    assert CopilotAdapter().wakes_idle
    assert not CursorAdapter().wakes_idle


def test_both_adapters_are_in_the_registry() -> None:
    """Adding an adapter is one list entry."""
    assert {make().name for make in HARNESS_ADAPTERS} >= {"copilot", "cursor"}


def test_install_copilot_writes_session_hooks(cli: CliRunner, tmp_path: Path) -> None:
    """The hooks file registers on sessionStart and unregisters on sessionEnd."""
    result = cli.invoke(app, ["install", "copilot", "--home", str(tmp_path)])
    assert result.exit_code == 0
    data = json.loads((tmp_path / "hooks" / "vox.json").read_text())
    start = data["hooks"]["sessionStart"][0]
    assert data["version"] == 1
    assert "hook copilot start" in start["bash"]
    assert "hook copilot end" in data["hooks"]["sessionEnd"][0]["bash"]


def test_install_copilot_twice_changes_nothing(cli: CliRunner, tmp_path: Path) -> None:
    """Running install again leaves one entry per event."""
    for _ in range(2):
        cli.invoke(app, ["install", "copilot", "--home", str(tmp_path)])
    data = json.loads((tmp_path / "hooks" / "vox.json").read_text())
    assert len(data["hooks"]["sessionStart"]) == 1


def test_install_cursor_adds_hooks_and_mcp_server_keeping_the_rest(
    cli: CliRunner, tmp_path: Path
) -> None:
    """Cursor's hooks and MCP files keep what was already there."""
    (tmp_path / "hooks.json").write_text(
        json.dumps({"version": 1, "hooks": {"stop": [{"command": "mine"}]}})
    )
    (tmp_path / "mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}})
    )
    for _ in range(2):
        result = cli.invoke(app, ["install", "cursor", "--home", str(tmp_path)])
        assert result.exit_code == 0
    hooks = json.loads((tmp_path / "hooks.json").read_text())["hooks"]
    mcp = json.loads((tmp_path / "mcp.json").read_text())["mcpServers"]
    assert hooks["stop"] == [{"command": "mine"}]
    assert len(hooks["sessionStart"]) == 1
    assert "hook cursor start" in hooks["sessionStart"][0]["command"]
    assert mcp["other"] == {"command": "x"}
    assert mcp["vox"]["args"] == ["mcp"]


def test_install_leaves_a_file_that_is_not_json_alone(
    cli: CliRunner, tmp_path: Path
) -> None:
    """A broken hooks file is reported, not overwritten."""
    (tmp_path / "hooks.json").write_text("not json")
    result = cli.invoke(app, ["install", "cursor", "--home", str(tmp_path)])
    assert result.exit_code != 0
    assert (tmp_path / "hooks.json").read_text() == "not json"


@pytest.fixture
def copilot_fakes(fakes: FakeEngine) -> FakeEngine:
    fakes.harness = CopilotAdapter()  # type: ignore[assignment]
    return fakes


@pytest.mark.usefixtures("copilot_fakes")
def test_copilot_start_hook_registers_and_tells_the_agent_how_to_wait(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    """The session registers and its context names the agent ID and the waiting call."""
    cli.invoke(app, ["config", "set", "daemon.agents_allowed", "true"])
    result = hook(cli, "copilot", "start", {"sessionId": "s1", "cwd": "/work/vox"})
    assert result.exit_code == 0
    reply = json.loads(result.output)
    listing = json.loads(
        cli.invoke(
            app,
            [
                "agent",
                "register",
                "--session",
                "s1",
                "--harness",
                "copilot",
                "--folder",
                "/work/vox",
                "--json",
            ],
        ).output
    )
    assert listing["resumed"] is True
    assert listing["delivery"]["wait_only"] is True
    assert listing["agent_id"] in reply["additionalContext"]
    assert "inbox" in reply["additionalContext"]
    assert "--wait" in reply["additionalContext"]


def test_cursor_start_hook_registers_and_names_the_mcp_call(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    """Cursor's context points at the MCP tool and passes the agent ID on."""
    cli.invoke(app, ["config", "set", "daemon.agents_allowed", "true"])
    result = hook(
        cli, "cursor", "start", {"session_id": "c1", "workspace_roots": ["/work/pup"]}
    )
    reply = json.loads(result.output)
    assert reply["env"]["VOX_AGENT"] in reply["additional_context"]
    assert "wait=true" in reply["additional_context"]


def test_end_hook_closes_the_session(cli: CliRunner, daemon: DaemonThread) -> None:
    """After sessionEnd the session resumes as the same agent (it only closed)."""
    cli.invoke(app, ["config", "set", "daemon.agents_allowed", "true"])
    first = json.loads(
        hook(
            cli, "cursor", "start", {"session_id": "c1", "workspace_roots": ["/w"]}
        ).output
    )
    ended = hook(cli, "cursor", "end", {"session_id": "c1", "workspace_roots": ["/w"]})
    assert ended.exit_code == 0
    again = json.loads(
        hook(
            cli, "cursor", "start", {"session_id": "c1", "workspace_roots": ["/w"]}
        ).output
    )
    assert again["env"]["VOX_AGENT"] == first["env"]["VOX_AGENT"]


@pytest.mark.parametrize("harness", ["copilot", "cursor"])
def test_hooks_stay_quiet_when_no_daemon_runs(cli: CliRunner, harness: str) -> None:
    """A hook never breaks the harness: no Daemon means exit 0 and no output."""
    result = hook(cli, harness, "start", {"sessionId": "s", "session_id": "s"})
    assert result.exit_code == 0
    assert result.output == ""


def test_unknown_hook_event_is_refused(cli: CliRunner) -> None:
    """Only start and end exist."""
    assert hook(cli, "cursor", "bogus", {}).exit_code != 0
