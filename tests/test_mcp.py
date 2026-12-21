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


# --- Parity: every tool with a CLI twin answers what `--json` prints ----------------

VOLATILE = {"id", "agent_id", "question_id", "dictation_id", "time", "expires_at"}
"""Values that differ between any two calls (fresh IDs and clock times)."""

Call = tuple[dict[str, object], list[str]]
"""One call, as MCP arguments and as the CLI's argv (without `--json`)."""


def masked(reply: object, volatile: set[str] = VOLATILE) -> object:
    if isinstance(reply, dict):
        return {
            k: "*" if k in volatile else masked(v, volatile) for k, v in reply.items()
        }
    if isinstance(reply, list):
        return [masked(item, volatile) for item in reply]
    return reply


NAMED_BY_ORDER = {"register"}
"""A second agent in one folder is named "parity 2": its name depends on who came first."""


class Parity:
    """A running Daemon with agents allowed and one registered agent."""

    def __init__(self, cli: CliRunner, daemon: DaemonThread) -> None:
        self.cli, self.daemon = cli, daemon
        allow_agents(cli)
        self.agent = str(self.cli_json(["agent", "register"])["agent_id"])

    def cli_json(self, argv: list[str]) -> dict[str, Any]:
        result = self.cli.invoke(app, [*argv, "--json"])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)  # type: ignore[no-any-return]

    def question(self) -> str:
        return str(
            self.cli_json(["ask", "Which?", "--agent", self.agent])["question_id"]
        )


def _status(_: Parity) -> Call:
    return {}, ["status"]


def _config_list(_: Parity) -> Call:
    return {}, ["config", "list"]


def _config_get(_: Parity) -> Call:
    return {"key": "speaking.voice"}, ["config", "get", "speaking.voice"]


def _config_set(_: Parity) -> Call:
    args = {"key": "speaking.voice", "value": "alba"}
    return args, ["config", "set", "speaking.voice", "alba"]


def _start(p: Parity) -> Call:
    p.cli.invoke(app, ["stop"])  # the mic is free for this call
    return {}, ["start"]


def _stop(p: Parity) -> Call:
    p.cli.invoke(app, ["start"])
    return {}, ["stop"]


def _text(_: Parity) -> Call:
    return {}, ["text"]


def _register(_: Parity) -> Call:
    args = {"harness": "generic", "folder": "/w/parity"}
    return args, ["agent", "register", "--harness", "generic", "--folder", "/w/parity"]


def _rename(p: Parity) -> Call:
    return {"agent": p.agent, "name": "docs"}, [
        "agent",
        "rename",
        "docs",
        "--agent",
        p.agent,
    ]


def _unregister(p: Parity) -> Call:
    return {"agent": p.agent}, ["agent", "unregister", p.agent]


def _inbox(p: Parity) -> Call:
    if not p.cli_json(["inbox", "--agent", p.agent, "--all"])["messages"]:
        p.daemon.post(p.agent, "hello")
    argv = ["inbox", "--agent", p.agent, "--all"]
    return {"agent": p.agent, "all": True}, argv


def _say(p: Parity) -> Call:
    return {"agent": p.agent, "text": "hi"}, ["say", "hi", "--agent", p.agent]


def _mute(_: Parity) -> Call:
    return {}, ["mute"]


def _ask(p: Parity) -> Call:
    return {"agent": p.agent, "text": "Which?"}, ["ask", "Which?", "--agent", p.agent]


def _cancel(p: Parity) -> Call:
    question = p.question()
    return {"question": question}, ["cancel", question]


TWINS = {
    "status": _status,
    "config_list": _config_list,
    "config_get": _config_get,
    "config_set": _config_set,
    "start": _start,
    "stop": _stop,
    "text": _text,
    "register": _register,
    "rename": _rename,
    "unregister": _unregister,
    "inbox": _inbox,
    "say": _say,
    "mute": _mute,
    "ask": _ask,
    "cancel": _cancel,
}


def test_every_tool_has_a_parity_case() -> None:
    assert set(TWINS) == {op for op, spec in OPERATIONS.items() if spec.mcp}


@pytest.mark.parametrize("op", sorted(TWINS))
def test_every_tool_replies_what_the_cli_json_prints(
    cli: CliRunner, daemon: DaemonThread, op: str
) -> None:
    parity = Parity(cli, daemon)
    args, argv = TWINS[op](parity)
    result = call_tool(f"vox_{op}", args)
    assert not result.is_error, payload(result)
    args, argv = TWINS[op](parity)
    volatile = VOLATILE | ({"name"} if op in NAMED_BY_ORDER else set())
    assert masked(payload(result), volatile) == masked(parity.cli_json(argv), volatile)
