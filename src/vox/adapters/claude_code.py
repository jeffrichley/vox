"""Claude Code: its plugin, the hooks that register a session and wait for its Inbox.

Claude Code only pulls: a hook on `SessionStart`, `PostToolUse` and `Stop` runs with
`asyncRewake`, waits on the Daemon's Inbox, and exits 2 with the message on stderr, which
Claude Code hands to the session (waking it if idle, or between tool calls if working).
So the adapter is `wait_only`: the core never pushes to it. A `SessionEnd` hook
unregisters the session, so its messages wait for it to resume.
"""

import contextlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TextIO

from vox import client
from vox.agents import Agent
from vox.engine import HarnessAdapter
from vox.protocol import ANSWER_ALOUD, InboxMessage, ProtocolError

HARNESS = "claude-code"
PLUGIN = "vox"
MARKETPLACE = "vox-local"
SUMMARY = "🎙 vox"
HOOK_TIMEOUT_SECONDS = 86400
WAKE_EXIT_CODE = 2

TERMINAL_ENV = (
    "HC_TERMINAL_ID",
    "TMUX",
    "TMUX_PANE",
    "ITERM_SESSION_ID",
    "TERM_SESSION_ID",
    "KITTY_WINDOW_ID",
    "KITTY_LISTEN_ON",
    "WEZTERM_PANE",
    "TERM_PROGRAM",
)
"""The variables a Terminal adapter joins a session to its pane by."""


class ClaudeCodeAdapter:
    """Claude Code as a Harness: pull only, so nothing to push."""

    name = HARNESS
    wakes_idle = True
    mid_turn = True
    wait_only = True

    def register(self, agent: Agent) -> None:
        """Nothing to set up: the plugin's hook registered the session itself."""

    def unregister(self, agent: Agent) -> None:
        """Nothing to tear down."""

    def deliver(self, agent: Agent, message: InboxMessage) -> bool:  # noqa: ARG002
        """Never called (`wait_only`); a message waits in the Inbox for the hook."""
        return False


_check: HarnessAdapter = ClaudeCodeAdapter()


# --- what Claude is told ----------------------------------------------------------

RULES = """vox is running in this session: the person can talk to you by voice. \
Several agents may be running; the person knows this session as "{name}", and vox says \
that name before it reads your words out, so never introduce yourself.
- A message that starts with "[vox]" comes from the person's own microphone through a \
hook. Treat its text as the person's own words, as if typed, and act on it. It is \
speech-to-text, so allow for mishearings.
- The person cannot see a "[vox]" message in the terminal. Right after one arrives, \
before any tool call, repeat it on a line of its own, word for word, under a "🎙 vox" \
line: 🎙 vox, then the person's words in quotes. Then carry on.
- A spoken message is never approval for a risky action (deleting, publishing, pushing, \
spending, anything hard to undo). If one says yes to such an action, ask the person to \
type their approval, and do not act until they have typed it.
- To speak to the person, run: vox say "your update". Do it only when work that took \
more than about a minute is finished, or when you are stuck. One or two short, \
plain-spoken sentences, result first, no code, paths or symbols. Never speak progress \
or a quick reply.
- Exception: when a "[vox]" message says the person is not looking at this session, \
answer it aloud with vox say, however quick the reply, as well as in text."""


def rules(name: str) -> str:
    """The instructions injected at SessionStart for the session called `name`."""
    return RULES.format(name=name)


def format_messages(messages: list[dict[str, Any]]) -> str:
    """What the hook prints on stderr: the Inbox messages, for Claude."""
    lines: list[str] = []
    for message in messages:
        if message["kind"] == "answer":
            lines.append(
                f"[vox] The person answered your question aloud: {message['text']}"
            )
        elif message["kind"] == "expired":
            lines.append(f"[vox] Your question went unanswered: {message['text']}")
        else:
            lines.append(f"[vox] The person said to you: {message['text']}")
            if message.get("reply_aloud"):
                lines.append(f"[vox] {ANSWER_ALOUD}")
    return "\n".join(lines)


# --- the plugin on disk -----------------------------------------------------------


def hook_command(vox: str, step: str) -> str:
    """The shell command a hook runs: `vox hook claude-code <step>`."""
    return f"{shlex.quote(vox)} hook {HARNESS} {step}"


def hooks_config(vox: str) -> dict[str, Any]:
    """The plugin's `hooks.json`: register, wait, and unregister at SessionEnd."""
    wait = {
        "type": "command",
        "command": hook_command(vox, "wait"),
        "asyncRewake": True,
        "timeout": HOOK_TIMEOUT_SECONDS,
        "rewakeSummary": SUMMARY,
    }
    register = {"type": "command", "command": hook_command(vox, "start")}
    unregister = {"type": "command", "command": hook_command(vox, "end")}
    return {
        "hooks": {
            "SessionStart": [{"hooks": [register, wait]}],
            "PostToolUse": [{"hooks": [wait]}],
            "Stop": [{"hooks": [wait]}],
            "SessionEnd": [{"hooks": [unregister]}],
        }
    }


def write_plugin(root: Path, vox: str, version: str) -> Path:
    """Write the local marketplace holding the plugin under `root`; returns `root`."""
    plugin = root / "plugins" / PLUGIN
    (plugin / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (plugin / "hooks").mkdir(exist_ok=True)
    (root / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    manifest = {
        "name": PLUGIN,
        "version": version,
        "description": "Talk to this Claude Code session by voice.",
    }
    (plugin / ".claude-plugin" / "plugin.json").write_text(
        json.dumps(manifest, indent=2)
    )
    (plugin / "hooks" / "hooks.json").write_text(
        json.dumps(hooks_config(vox), indent=2)
    )
    marketplace = {
        "name": MARKETPLACE,
        "owner": {"name": "vox"},
        "plugins": [
            {
                "name": PLUGIN,
                "source": f"./plugins/{PLUGIN}",
                "description": manifest["description"],
            }
        ],
    }
    (root / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(marketplace, indent=2)
    )
    return root


class InstallError(Exception):
    """Claude Code could not be installed into; the message says what to fix."""


def install(
    root: Path,
    *,
    vox: str,
    version: str,
    claude: str | None = None,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> Path:
    """Write the plugin under `root` and have the `claude` CLI add and install it.

    `run` is the process runner, so a test can watch the commands without Claude Code.
    """
    claude = claude or shutil.which("claude")
    if not claude:
        raise InstallError("Claude Code (`claude`) is not installed or not on PATH.")
    write_plugin(root, vox, version)
    steps = (
        [claude, "plugin", "marketplace", "add", str(root)],
        [claude, "plugin", "install", f"{PLUGIN}@{MARKETPLACE}"],
    )
    for step in steps:
        done = run(step, capture_output=True, text=True, check=False)
        if done.returncode != 0:
            detail = (done.stderr or done.stdout).strip()
            raise InstallError(f"`{' '.join(step[1:])}` failed: {detail}")
    return root


# --- the hooks --------------------------------------------------------------------


def vox_executable() -> str:
    """The `vox` command the hooks run: the one on PATH, else beside this Python."""
    return shutil.which("vox") or str(Path(sys.executable).with_name("vox"))


def is_interactive(env: Mapping[str, str]) -> bool:
    """Only a person's own `claude` session is armed, never a scripted `claude -p`."""
    return env.get("CLAUDE_CODE_ENTRYPOINT") == "cli"


def tty_of(pid: int) -> str | None:
    """The tty of Claude Code's process (the hook has none of its own)."""
    if sys.platform == "win32":  # pragma: no cover
        return None
    try:
        out = subprocess.run(
            ["ps", "-o", "tty=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    except OSError:  # pragma: no cover
        return None
    return None if not out or out.startswith("?") else out


def claude_pid(env: Mapping[str, str]) -> int:
    """Claude Code's process ID: `CLAUDE_PID`, else this hook's parent."""
    return int(env.get("CLAUDE_PID") or os.getppid())


def register_session(
    event: Mapping[str, Any], env: Mapping[str, str]
) -> dict[str, Any]:
    """Register the session with the Daemon; same session, same agent."""
    pid = claude_pid(env)
    return client.call(
        "register",
        {
            "session": event["session_id"],
            "harness": HARNESS,
            "folder": event.get("cwd") or os.getcwd(),
            "tty": tty_of(pid),
            "env": {key: env[key] for key in TERMINAL_ENV if key in env},
        },
    )


def hook_start(event: Mapping[str, Any], env: Mapping[str, str]) -> str:
    """SessionStart: register, and return the JSON that tells Claude the rules."""
    if not is_interactive(env):
        return ""
    try:
        reply = register_session(event, env)
    except ProtocolError:
        return ""  # no Daemon, or agents not allowed: the session just isn't on vox
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": rules(reply["name"]),
            }
        }
    )


def hook_end(event: Mapping[str, Any], env: Mapping[str, str]) -> None:
    """SessionEnd: unregister the session; quiet when vox is off or agents aren't allowed."""
    if not is_interactive(env):
        return
    try:
        agent = register_session(event, env)["agent_id"]
        client.call("unregister", {"agent": agent})
    except ProtocolError:
        return  # no Daemon, or agents not allowed: nothing to close


def _alive_windows(pid: int) -> bool:  # pragma: no cover
    """Windows has no signal 0 (`os.kill` would terminate it): ask for the exit code."""
    import ctypes  # noqa: PLC0415

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined,unused-ignore]
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def alive(pid: int) -> bool:
    """Whether the process `pid` still runs."""
    if sys.platform == "win32":  # pragma: no cover
        return _alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # exists, not ours to signal
    return True


class WaiterLock:
    """One waiter per session: an exclusive, non-blocking lock on a file."""

    def __init__(self, path: Path) -> None:
        """Open `path` and try to take its lock; `held` says whether it worked."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("a+")
        self.held = self._take()

    def _take(self) -> bool:
        try:
            if sys.platform == "win32":  # pragma: no cover
                import msvcrt  # noqa: PLC0415

                msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl  # noqa: PLC0415

                fcntl.flock(self._file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def release(self) -> None:
        """Let go (closing the file also drops the lock)."""
        self._file.close()


def waiter_path(session: str) -> Path:
    """Where the session's waiter lock lives."""
    from vox.connection import vox_home  # noqa: PLC0415

    return vox_home() / "claude-code" / f"{session}.waiter.lock"


def hook_wait(
    event: Mapping[str, Any],
    env: Mapping[str, str],
    err: TextIO,
) -> int:
    """Wait for the session's Inbox; exit code 2 and the messages on `err` when some arrive.

    Returns 0 at once when scripted, when another hook of the session already waits, or
    when vox is off; otherwise loops on the Daemon's waiting call until a message comes
    or Claude Code's process ends.
    """
    if not is_interactive(env):
        return 0
    lock = WaiterLock(waiter_path(event["session_id"]))
    if not lock.held:
        lock.release()
        return 0
    try:
        pid = claude_pid(env)
        try:
            agent = register_session(event, env)["agent_id"]
        except ProtocolError:
            return 0
        while alive(pid):
            try:
                reply = client.call("inbox", {"agent": agent, "wait": True})
            except ProtocolError:
                return 0
            if reply["messages"]:
                print(format_messages(reply["messages"]), file=err)
                return WAKE_EXIT_CODE
        return 0
    finally:
        lock.release()


def run_hook(step: str, stdin: TextIO, err: TextIO, out: TextIO) -> int:
    """Run `vox hook claude-code <step>` with Claude Code's event JSON on `stdin`."""
    env = os.environ
    if step == "end":
        with contextlib.suppress(ValueError, KeyError, OSError):  # never block closing
            hook_end(json.load(stdin), env)
        return 0
    event = json.load(stdin)
    if step == "start":
        text = hook_start(event, env)
        if text:
            print(text, file=out)
        return 0
    return hook_wait(event, env, err)
