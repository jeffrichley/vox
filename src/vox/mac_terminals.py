"""Terminal adapters for the Mac terminals, each asking its app over AppleScript.

Each script first checks the app is running (asking an app that is not would launch
it) and in front, and prints nothing if not, so the next adapter is asked. Output is
one value per line. The first ask of each app makes macOS show its Automation prompt;
refused, `osascript` fails and the adapter reports nothing.
"""

import subprocess
from collections.abc import Callable

from vox.engine import Focus

OSASCRIPT_SECONDS = 1.0
"""How long one query may take; the agent keys wait on it."""

Runner = Callable[[str], str | None]
"""Runs an AppleScript and returns what it printed, None if it failed."""


def run_osascript(script: str) -> str | None:
    """Run `script` with `osascript`; None if it fails, is refused or takes too long."""
    try:
        done = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=OSASCRIPT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _script(app: str, query: str) -> str:
    """A script that prints `query`'s lines when `app` is running and in front."""
    return (
        f'if application "{app}" is running then\n'
        f'tell application "{app}"\n'
        "if frontmost then\n"
        f"return {query}\n"
        "end if\n"
        "end tell\n"
        "end if\n"
        'return ""'
    )


def _lines(output: str | None, count: int) -> list[str] | None:
    """`count` non-empty lines of `output`, or None if it holds fewer."""
    lines = (output or "").strip("\n").split("\n")
    return (
        lines if len(lines) == count and all(line.strip() for line in lines) else None
    )


class ITermTerminal:
    """iTerm2: the tty of the current session of the current window."""

    name = "iterm2"

    def __init__(self, run: Runner = run_osascript) -> None:
        """Build on `run`, which runs an AppleScript."""
        self._run = run

    def focused(self) -> Focus | None:
        """The focused session's tty, or None if iTerm2 is not in front."""
        lines = _lines(
            self._run(_script("iTerm", "tty of current session of current window")), 1
        )
        return None if lines is None else Focus(kind=self.name, tty=lines[0].strip())


class AppleTerminal:
    """Terminal.app: the tty of the selected tab of the front window (it has no splits)."""

    name = "terminal"

    def __init__(self, run: Runner = run_osascript) -> None:
        """Build on `run`, which runs an AppleScript."""
        self._run = run

    def focused(self) -> Focus | None:
        """The selected tab's tty, or None if Terminal.app is not in front."""
        lines = _lines(
            self._run(_script("Terminal", "tty of selected tab of front window")), 1
        )
        return None if lines is None else Focus(kind=self.name, tty=lines[0].strip())


class GhosttyTerminal:
    """Ghostty: the focused terminal's ID and folder; 1.3 tells no tty."""

    name = "ghostty"

    def __init__(self, run: Runner = run_osascript) -> None:
        """Build on `run`, which runs an AppleScript."""
        self._run = run

    def focused(self) -> Focus | None:
        """The focused terminal, or None if Ghostty is not in front."""
        term = "focused terminal of selected tab of front window"
        query = f"(id of {term}) & linefeed & (working directory of {term})"
        lines = _lines(self._run(_script("Ghostty", query)), 2)
        if lines is None:
            return None
        return Focus(kind=self.name, pane_id=lines[0].strip(), folder=lines[1].strip())
