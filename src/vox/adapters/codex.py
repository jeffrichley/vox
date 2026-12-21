"""Codex: hooks register its sessions, `codex queue` pushes messages into them.

Codex's `SessionStart` and `SessionEnd` hooks run `vox codex-hook`, which registers
the session under its thread ID. The Daemon pushes with `codex queue --thread <id>`:
an idle session starts a turn; a working one takes the message when its turn ends,
because Codex has no mid-turn push yet (`mid_turn` is False).
"""

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from vox.agents import Agent
from vox.protocol import InboxMessage

logger = logging.getLogger(__name__)

HARNESS = "codex"
PUSH_SECONDS = 30.0
HOOK_COMMAND = "codex-hook"
HOOK_EVENTS = {"SessionStart": "session-start", "SessionEnd": "session-end"}
TERMINAL_ENV_PREFIXES = (
    "TERM_PROGRAM",
    "ITERM_",
    "TMUX",
    "HERDR",
    "WEZTERM_",
    "GHOSTTY_",
    "KITTY_",
    "WT_",
)
"""Environment variables that say which terminal the session runs in."""


class CodexAdapter:
    """Pushes Inbox messages into Codex sessions with `codex queue`."""

    name = HARNESS
    wakes_idle = True
    mid_turn = False
    wait_only = False

    def __init__(self, command: list[str] | None = None) -> None:
        """Run `command` as the `codex` program; default the one on PATH."""
        self._command = command or ["codex"]

    def register(self, agent: Agent) -> None:
        """Nothing to set up: the session is reached by its thread ID."""

    def unregister(self, agent: Agent) -> None:
        """Nothing to tear down."""

    def deliver(self, agent: Agent, message: InboxMessage) -> bool:
        """Queue `message` on the agent's thread; True if `codex queue` took it."""
        if not agent.session:
            return False
        argv = [
            *self._command,
            "queue",
            "--thread",
            agent.session,
            "--message",
            f"[vox {message.kind}] {message.heard}",
        ]
        try:
            done = subprocess.run(
                argv,
                capture_output=True,
                timeout=PUSH_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            logger.warning("codex queue did not run for agent %s", agent.name)
            return False
        if done.returncode != 0:
            logger.warning("codex queue refused for agent %s", agent.name)
        return done.returncode == 0


def codex_home() -> Path:
    """Codex's config directory: `$CODEX_HOME`, else `~/.codex`."""
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def vox_program() -> str:
    """The command that runs vox: the `vox` on PATH, else this Python's module."""
    found = shutil.which("vox")
    return found if found else f'"{sys.executable}" -m vox'


def _is_ours(group: dict[str, Any]) -> bool:
    return any(
        HOOK_COMMAND in str(hook.get("command", "")) for hook in group.get("hooks", [])
    )


def install_hooks(home: Path, program: str) -> Path:
    """Add vox's hooks to `<home>/hooks.json`, keeping others; safe to repeat."""
    path = home / "hooks.json"
    config: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}
    hooks = config.setdefault("hooks", {})
    for event, argument in HOOK_EVENTS.items():
        groups = [g for g in hooks.get(event, []) if not _is_ours(g)]
        groups.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": f"{program} {HOOK_COMMAND} {argument}",
                    }
                ]
            }
        )
        hooks[event] = groups
    home.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2) + "\n")
    return path


def terminal_env(environ: dict[str, str]) -> dict[str, str]:
    """The part of `environ` that names the session's terminal."""
    return {
        key: value
        for key, value in environ.items()
        if key.startswith(TERMINAL_ENV_PREFIXES)
    }


def session_tty(ppid: int) -> str | None:
    """The tty of process `ppid` (Codex), if it has one; None where `ps` has no answer."""
    if sys.platform == "win32":
        return None
    try:
        done = subprocess.run(
            ["ps", "-o", "tty=", "-p", str(ppid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    tty = done.stdout.strip()
    return None if not tty or tty.startswith("?") else tty
