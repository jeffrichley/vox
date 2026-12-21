import json
import logging
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp.client import Client
from mcp.types import CallToolResult, TextContent
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox import client
from vox.cli import app
from vox.connection import Endpoint
from vox.daemon import OPERATIONS
from vox.mcp_surface import build_server
from vox.protocol import ErrorKind, ProtocolError


def call_tool(name: str, args: dict[str, object] | None = None) -> CallToolResult:
    async def run() -> CallToolResult:
        async with Client(build_server()) as client:
            return await client.call_tool(name, args or {})

    return anyio.run(run)


def tool_names() -> set[str]:
    async def run() -> set[str]:
        async with Client(build_server()) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    return anyio.run(run)


def payload(result: CallToolResult) -> dict[str, object]:
    content = result.content[0]
    assert isinstance(content, TextContent)
    return json.loads(content.text)  # type: ignore[no-any-return]


def test_offers_vox_status() -> None:
    assert "vox_status" in tool_names()


def test_offers_a_tool_for_every_registered_operation() -> None:
    assert tool_names() == {f"vox_{op}" for op, spec in OPERATIONS.items() if spec.mcp}


def test_vox_status_matches_the_cli_json(cli: CliRunner, daemon: DaemonThread) -> None:
    result = call_tool("vox_status")
    assert not result.is_error
    assert payload(result) == json.loads(cli.invoke(app, ["status", "--json"]).output)


def test_a_failure_is_a_tool_error_with_the_cli_error_json(cli: CliRunner) -> None:
    result = call_tool("vox_status")
    assert result.is_error
    assert payload(result) == json.loads(cli.invoke(app, ["status", "--json"]).output)
    assert payload(result)["error"]["kind"] == "daemon_not_running"  # type: ignore[index]


def test_an_unknown_tool_is_a_tool_error() -> None:
    result = call_tool("vox_nope")
    assert result.is_error
    assert payload(result)["error"]["kind"] == "invalid_request"  # type: ignore[index]


def test_it_never_starts_the_daemon(vox_home: Path) -> None:
    call_tool("vox_status")
    with pytest.raises((OSError, ValueError)):
        Endpoint.for_home(vox_home).connect()


def test_vox_mcp_is_a_command(cli: CliRunner) -> None:
    assert "mcp" in cli.invoke(app, ["--help"]).output


def allow_agents(cli: CliRunner) -> None:
    cli.invoke(app, ["config", "set", "daemon.agents_allowed", "true"])


def test_config_list_and_get_match_the_cli_json(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    allow_agents(cli)
    listed = payload(call_tool("vox_config_list"))
    assert listed == json.loads(cli.invoke(app, ["config", "list", "--json"]).output)
    got = payload(call_tool("vox_config_get", {"key": "speaking.voice"}))
    cli_got = cli.invoke(app, ["config", "get", "speaking.voice", "--json"])
    assert got == json.loads(cli_got.output)


def test_config_set_matches_the_cli_json(cli: CliRunner, daemon: DaemonThread) -> None:
    allow_agents(cli)
    result = call_tool("vox_config_set", {"key": "speaking.voice", "value": "alba"})
    assert not result.is_error
    cli_set = cli.invoke(app, ["config", "set", "speaking.voice", "alba", "--json"])
    assert payload(result) == json.loads(cli_set.output)
    assert daemon.daemon.settings.current.speaking.voice == "alba"


def test_the_audit_log_names_the_agent(
    cli: CliRunner, daemon: DaemonThread, caplog: pytest.LogCaptureFixture
) -> None:
    allow_agents(cli)
    with caplog.at_level(logging.INFO, logger="vox.settings"):
        call_tool(
            "vox_config_set",
            {"key": "speaking.voice", "value": "alba", "who": "Travel"},
        )
    assert "by agent Travel" in caplog.text


def test_an_agent_cannot_pose_as_the_person(
    cli: CliRunner, daemon: DaemonThread, caplog: pytest.LogCaptureFixture
) -> None:
    allow_agents(cli)
    with caplog.at_level(logging.INFO, logger="vox.settings"):
        call_tool(
            "vox_config_set", {"key": "speaking.voice", "value": "alba", "who": "cli"}
        )
    assert "by agent cli" in caplog.text


def test_an_agents_change_shows_a_notice_and_speaks_nothing(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    allow_agents(cli)
    call_tool(
        "vox_config_set", {"key": "speaking.voice", "value": "alba", "who": "Travel"}
    )
    assert fakes.display.notices == ["Travel set voice → alba"]
    assert fakes.speech_out.spoken == []


def test_the_persons_change_shows_no_notice(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    cli.invoke(app, ["config", "set", "speaking.voice", "alba"])
    assert fakes.display.notices == []


def test_a_change_is_global_not_per_agent(cli: CliRunner, daemon: DaemonThread) -> None:
    allow_agents(cli)
    call_tool("vox_config_set", {"key": "speaking.voice", "value": "alba", "who": "A"})
    got = payload(call_tool("vox_config_get", {"key": "speaking.voice", "who": "B"}))
    assert got["value"] == "alba"


def tool_schema(name: str) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        async with Client(build_server()) as client:
            tools = (await client.list_tools()).tools
            return next(t for t in tools if t.name == name).input_schema

    return anyio.run(run)


def test_a_tool_with_arguments_offers_their_schema() -> None:
    schema = tool_schema("vox_inbox")
    assert {"agent", "wait", "timeout", "all"} <= set(schema["properties"])
    assert schema["required"] == ["agent"]


def test_agents_can_say_and_mute_but_there_is_no_unmute() -> None:
    names = tool_names()
    assert {"vox_say", "vox_mute"} <= names
    assert "vox_unmute" not in names


def test_calling_unmute_through_mcp_is_refused_and_leaves_the_mute(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    assert payload(call_tool("vox_mute"))["muted"] is True
    result = call_tool("vox_unmute")
    assert result.is_error
    assert payload(call_tool("vox_status"))["muted"] is True


def test_vox_say_matches_the_cli_json(cli: CliRunner, daemon: DaemonThread) -> None:
    cli.invoke(app, ["config", "set", "daemon.agents_allowed", "true"])
    agent = json.loads(cli.invoke(app, ["agent", "register", "--json"]).output)
    reply = payload(call_tool("vox_say", {"agent": agent["agent_id"], "text": "hi"}))
    assert set(reply) == {"protocol", "ok", "id", "dropped"}


def error_kind(result: CallToolResult) -> object:
    assert result.is_error
    return payload(result)["error"]["kind"]  # type: ignore[index]


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("vox_config_list", {}),
        ("vox_config_get", {"key": "speaking.voice"}),
        ("vox_config_set", {"key": "speaking.voice", "value": "alba"}),
    ],
)
def test_config_over_mcp_is_refused_while_agents_are_not_allowed(
    daemon: DaemonThread, tool: str, args: dict[str, object]
) -> None:
    assert error_kind(call_tool(tool, args)) == "agents_not_allowed"
    assert daemon.daemon.settings.current.speaking.voice != "alba"


def test_vox_status_stays_allowed_while_agents_are_not_allowed(
    daemon: DaemonThread,
) -> None:
    assert not call_tool("vox_status").is_error


@pytest.mark.parametrize("who", [None, "Travel", "cli"])
def test_an_agent_can_never_set_agents_allowed(
    cli: CliRunner, daemon: DaemonThread, who: str | None
) -> None:
    allow_agents(cli)
    args: dict[str, object] = {"key": "daemon.agents_allowed", "value": False}
    if who:
        args["who"] = who
    assert error_kind(call_tool("vox_config_set", args)) == "agents_not_allowed"
    assert daemon.daemon.settings.current.daemon.agents_allowed is True


def test_an_agent_who_over_the_wire_cannot_set_agents_allowed(
    daemon: DaemonThread,
) -> None:
    with pytest.raises(ProtocolError) as refused:
        client.call(
            "config_set",
            {"key": "daemon.agents_allowed", "value": True, "who": "agent Travel"},
        )
    assert refused.value.kind == ErrorKind.AGENTS_NOT_ALLOWED
