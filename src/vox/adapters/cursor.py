"""Cursor (preview): the waiting call runs as an MCP call.

Cursor's docs have moved to docs.grok.com (the product is now branded Grok Build), so
names here follow those pages and want a live check. The adapter is `wait_only`: the
`sessionStart` hook registers the session and tells the agent to call the `inbox` tool
of the `vox` MCP server with `wait` true; it returns when a message arrives or the
wait times out (empty), and the agent calls it again.
"""

from pathlib import Path
from typing import Any

from vox.adapters.preview import (
    WaitOnlyAdapter,
    hook_command,
    merge_hooks,
    read_json,
    register_session,
    unregister_session,
    vox_command,
    write_json,
)

NAME = "cursor"


class CursorAdapter(WaitOnlyAdapter):
    """Preview: an MCP call the agent holds open; no push, no waking an idle session."""

    def __init__(self) -> None:
        """Set the flags."""
        super().__init__(name=NAME, wakes_idle=False)


def cursor_home(home: Path | None = None) -> Path:
    """`~/.cursor`."""
    return home or Path.home() / ".cursor"


def install(home: Path | None = None) -> tuple[Path, Path]:
    """Add our hooks to `hooks.json` and the `vox` server to `mcp.json`; others stay."""
    root = cursor_home(home)
    hooks_path, mcp_path = root / "hooks.json", root / "mcp.json"
    hooks = merge_hooks(
        read_json(hooks_path),
        {
            "sessionStart": {"command": hook_command(NAME, "start"), "timeout": 30},
            "sessionEnd": {"command": hook_command(NAME, "end"), "timeout": 30},
        },
    )
    write_json(hooks_path, hooks)
    mcp = read_json(mcp_path)
    mcp.setdefault("mcpServers", {})["vox"] = {
        "type": "stdio",
        "command": vox_command(),
        "args": ["mcp"],
    }
    write_json(mcp_path, mcp)
    return hooks_path, mcp_path


def instructions(agent_id: str, name: str) -> str:
    """What the agent is told at session start."""
    return (
        f"You are voice agent '{name}' (vox agent {agent_id}). To hear what the user "
        f"says to you, call the vox MCP tool `inbox` with agent='{agent_id}' and "
        "wait=true. An empty list means nothing was said: call it again. After acting "
        "on a message, call it again too."
    )


def _folder(payload: dict[str, Any]) -> str | None:
    roots = payload.get("workspace_roots") or []
    return str(roots[0]) if roots else payload.get("cwd")


def session_start(payload: dict[str, Any]) -> dict[str, Any]:
    """The sessionStart hook: register the session; the output carries the instructions."""
    reply = register_session(NAME, payload.get("session_id"), _folder(payload))
    if reply is None:
        return {}
    return {
        "additional_context": instructions(reply["agent_id"], reply["name"]),
        "env": {"VOX_AGENT": reply["agent_id"]},
    }


def session_end(payload: dict[str, Any]) -> dict[str, Any]:
    """The sessionEnd hook: tell the Daemon the session closed."""
    unregister_session(NAME, payload.get("session_id"), _folder(payload))
    return {}
