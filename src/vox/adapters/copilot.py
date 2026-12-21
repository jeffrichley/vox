"""Copilot CLI (preview): the waiting call runs as a background shell that wakes the agent.

Copilot CLI has no way to push into a session, so this adapter is `wait_only`. The
`sessionStart` hook registers the session and tells the agent to run
`vox inbox --wait` in a background (async) shell; when that shell ends, Copilot
starts a turn with its output, and the agent starts the wait again.
"""

import os
from pathlib import Path
from typing import Any

from vox.adapters.preview import (
    WaitOnlyAdapter,
    hook_command,
    merge_hooks,
    read_json,
    register_session,
    unregister_session,
    write_json,
)

NAME = "copilot"


class CopilotAdapter(WaitOnlyAdapter):
    """Preview: a finished background shell wakes an idle session; no push."""

    def __init__(self) -> None:
        """Set the flags."""
        super().__init__(name=NAME, wakes_idle=True)


def hooks_file(home: Path | None = None) -> Path:
    """`~/.copilot/hooks/vox.json` (`$COPILOT_HOME` moves `~/.copilot`)."""
    root = home or Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")
    return root / "hooks" / "vox.json"


def install(home: Path | None = None) -> Path:
    """Write the hooks file; running it again changes nothing."""
    path = hooks_file(home)
    command = hook_command(NAME, "start")
    end = hook_command(NAME, "end")
    data = merge_hooks(
        read_json(path),
        {
            "sessionStart": {
                "type": "command",
                "bash": command,
                "powershell": command,
                "timeoutSec": 30,
            },
            "sessionEnd": {
                "type": "command",
                "bash": end,
                "powershell": end,
                "timeoutSec": 30,
            },
        },
    )
    write_json(path, data)
    return path


def instructions(agent_id: str, name: str) -> str:
    """What the agent is told at session start."""
    return (
        f"You are voice agent '{name}' (vox agent {agent_id}). To hear what the user "
        f"says to you, run `vox inbox --agent {agent_id} --wait` as a background shell "
        "(async/detached). When it exits, read its output; empty output means nothing "
        "was said, so start it again. After acting on a message, start it again too."
    )


def session_start(payload: dict[str, Any]) -> dict[str, Any]:
    """The sessionStart hook: register the session; the output carries the instructions."""
    reply = register_session(NAME, payload.get("sessionId"), payload.get("cwd"))
    if reply is None:
        return {}
    return {"additionalContext": instructions(reply["agent_id"], reply["name"])}


def session_end(payload: dict[str, Any]) -> dict[str, Any]:
    """The sessionEnd hook: tell the Daemon the session closed."""
    unregister_session(NAME, payload.get("sessionId"), payload.get("cwd"))
    return {}
