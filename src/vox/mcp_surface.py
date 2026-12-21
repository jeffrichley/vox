"""The MCP Surface: every Daemon operation offered as an MCP tool `vox_<op>`.

The tools come from the operation registry in `vox.daemon`, so a new operation shows
up here with no change to this file. A tool returns the same JSON the CLI prints with
`--json`; a failure is an MCP tool error carrying the CLI's error JSON. This Surface
only calls the Daemon: it never starts one.
"""

import asyncio
import json
from typing import Any

from mcp import types
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server

from vox import client
from vox.daemon import OPERATIONS, Operation
from vox.protocol import ErrorKind, ProtocolError
from vox.settings import agent_who

TOOL_PREFIX = "vox_"


def _tool(spec: Operation) -> types.Tool:
    description = (spec.handler.__doc__ or spec.name).strip()
    return types.Tool(
        name=f"{TOOL_PREFIX}{spec.name}",
        description=description,
        input_schema=spec.args.model_json_schema()
        if spec.args
        else {"type": "object", "additionalProperties": True},
    )


def _result(payload: str, *, is_error: bool) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=payload)], is_error=is_error
    )


async def _list_tools(
    ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
) -> types.ListToolsResult:
    del ctx, params
    return types.ListToolsResult(
        tools=[_tool(spec) for spec in OPERATIONS.values() if spec.mcp]
    )


def _with_who(
    ctx: ServerRequestContext[Any], op: str, arguments: dict[str, Any] | None
) -> dict[str, Any] | None:
    """A settings call names the agent that made it; the agent cannot pose as the person."""
    if op not in {"config_list", "config_get", "config_set"}:
        return arguments
    given = (arguments or {}).get("who")
    params = ctx.session.client_params
    name = given if isinstance(given, str) and given else None
    name = name or (params.client_info.name if params else "an agent")
    return {**(arguments or {}), "who": agent_who(name)}


async def _call_tool(
    ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
) -> types.CallToolResult:
    op = params.name.removeprefix(TOOL_PREFIX)
    try:
        if (
            not params.name.startswith(TOOL_PREFIX)
            or op not in OPERATIONS
            or not OPERATIONS[op].mcp
        ):
            raise ProtocolError(
                ErrorKind.INVALID_REQUEST, f"No tool named `{params.name}`."
            )
        args = _with_who(ctx, op, params.arguments)
        reply = await asyncio.to_thread(client.call, op, args)
    except ProtocolError as error:
        return _result(error.reply().model_dump_json(), is_error=True)
    return _result(json.dumps(reply), is_error=False)


def build_server() -> Server[Any]:
    """The MCP server, with one tool per registered operation."""
    return Server("vox", on_list_tools=_list_tools, on_call_tool=_call_tool)


async def serve_stdio() -> None:  # pragma: no cover
    """Serve MCP over stdin and stdout until the client disconnects."""
    server = build_server()
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())
