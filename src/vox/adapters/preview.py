"""What the preview adapters (Copilot CLI, Cursor) share: a wait-only adapter and hook files.

Both harnesses only pull: the session runs the waiting call (`vox inbox --wait`) and
the Daemon never pushes. Their hooks register the session when it starts.
"""

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vox import client
from vox.agents import Agent
from vox.protocol import InboxMessage, ProtocolError

HOOK_MARKER = "hook"
"""Our hook commands are `<vox> hook <harness> <start|end>`; `hook` tells them apart."""


@dataclass
class WaitOnlyAdapter:
    """A harness that pulls: nothing to set up per session, nothing to push."""

    name: str
    wakes_idle: bool
    mid_turn: bool = False
    wait_only: bool = True

    def register(self, agent: Agent) -> None:
        """Nothing to tell the harness: its hook already registered the session."""

    def unregister(self, agent: Agent) -> None:
        """Nothing to tell the harness."""

    def deliver(self, agent: Agent, message: InboxMessage) -> bool:  # noqa: ARG002
        """Never pushed (`wait_only`); the message waits for the waiting call."""
        return False


def vox_command() -> str:
    """The `vox` to put in a hook: its full path if found, else the bare name."""
    found = shutil.which("vox")
    if found:
        return found
    return (
        str(Path(sys.argv[0]).resolve()) if Path(sys.argv[0]).name == "vox" else "vox"
    )


def hook_command(harness: str, event: str) -> str:
    """The command line a harness runs for one hook event."""
    return f"{vox_command()} {HOOK_MARKER} {harness} {event}"


def is_ours(entry: object) -> bool:
    """Whether a hook entry in a harness's file is one `vox install` wrote."""
    if not isinstance(entry, dict):
        return False
    command = " ".join(
        str(entry.get(key, "")) for key in ("command", "bash", "powershell")
    )
    return f" {HOOK_MARKER} " in command and "vox" in command


def read_json(path: Path) -> dict[str, Any]:
    """The JSON object in `path`; empty if it isn't there yet."""
    if not path.exists():
        return {}
    loaded = json.loads(path.read_text(encoding="utf-8") or "{}")
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} is not a JSON object")
    return loaded


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Write `data` as JSON, making the folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def merge_hooks(
    data: dict[str, Any], entries: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """`data` with our hook `entries` (event -> entry) set once; others' hooks stay."""
    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    for event, entry in entries.items():
        kept = [other for other in hooks.get(event, []) if not is_ours(other)]
        hooks[event] = [*kept, entry]
    return data


def register_session(
    harness: str,
    session: str | None,
    folder: str | None,
    env: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Register a session with the Daemon; None when it can't (the hook must not fail)."""
    try:
        return client.call(
            "register",
            {
                "harness": harness,
                "session": session,
                "folder": folder or os.getcwd(),
                "env": env or {},
            },
        )
    except (ProtocolError, OSError):
        return None


def unregister_session(harness: str, session: str | None, folder: str | None) -> None:
    """Tell the Daemon a session closed; quietly nothing if it can't."""
    reply = register_session(harness, session, folder)  # same session, same ID
    if reply is None:
        return
    try:
        client.call("unregister", {"agent": reply["agent_id"]})
    except (ProtocolError, OSError):
        return
