"""The Mac terminal adapters, against recorded output of each terminal's query.

The recordings are what `osascript` printed for each query on Jeff's terminals; no
test drives a real terminal.
"""

import subprocess
from pathlib import Path

import pytest

from vox.engine import Focus
from vox.mac_terminals import (
    AppleTerminal,
    GhosttyTerminal,
    ITermTerminal,
    run_osascript,
)
from vox.terminals import terminal_adapters

ITERM_FRONT = "/dev/ttys004\n"
TERMINAL_FRONT = "/dev/ttys011\n"
GHOSTTY_FRONT = "6F1E5A52-3B0C-4E0D-9C57-2D7E0B8C9A41\n/Users/jeff/workspaces/vox\n"
NOT_FRONT = "\n"  # what each script prints when its app is not in front


class Asked:
    """A runner that records the script it was given and replies with a recording."""

    def __init__(self, reply: str | None) -> None:
        self.reply = reply
        self.scripts: list[str] = []

    def __call__(self, script: str) -> str | None:
        self.scripts.append(script)
        return self.reply


def test_iterm_reports_the_focused_sessions_tty() -> None:
    assert ITermTerminal(Asked(ITERM_FRONT)).focused() == Focus(
        kind="iterm2", tty="/dev/ttys004"
    )


def test_terminal_app_reports_the_selected_tabs_tty() -> None:
    assert AppleTerminal(Asked(TERMINAL_FRONT)).focused() == Focus(
        kind="terminal", tty="/dev/ttys011"
    )


def test_ghostty_reports_the_focused_terminals_id_and_folder_but_no_tty() -> None:
    assert GhosttyTerminal(Asked(GHOSTTY_FRONT)).focused() == Focus(
        kind="ghostty",
        pane_id="6F1E5A52-3B0C-4E0D-9C57-2D7E0B8C9A41",
        folder="/Users/jeff/workspaces/vox",
    )


@pytest.mark.parametrize("adapter", [ITermTerminal, AppleTerminal, GhosttyTerminal])
@pytest.mark.parametrize("reply", [NOT_FRONT, "", None, "/dev/ttys004\nextra\nlines\n"])
def test_a_terminal_not_in_front_or_with_a_failed_query_reports_nothing(
    adapter: type[ITermTerminal], reply: str | None
) -> None:
    assert adapter(Asked(reply)).focused() is None


@pytest.mark.parametrize(
    ("adapter", "app"),
    [
        (ITermTerminal, "iTerm"),
        (AppleTerminal, "Terminal"),
        (GhosttyTerminal, "Ghostty"),
    ],
)
def test_each_query_asks_only_its_own_app_and_only_if_it_is_running(
    adapter: type[ITermTerminal], app: str
) -> None:
    asked = Asked(NOT_FRONT)
    adapter(asked).focused()
    [script] = asked.scripts
    assert script.startswith(f'if application "{app}" is running')


def test_osascript_output_is_returned_when_it_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout=ITERM_FRONT, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert run_osascript("script") == ITERM_FRONT


def test_a_refused_automation_prompt_gives_no_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refused(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="Not authorized to send Apple events (-1743)"
        )

    monkeypatch.setattr(subprocess, "run", refused)
    assert run_osascript("script") is None


@pytest.mark.parametrize(
    "error", [subprocess.TimeoutExpired("osascript", 1), OSError()]
)
def test_a_slow_or_missing_osascript_gives_no_output(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def broken(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        raise error

    monkeypatch.setattr(subprocess, "run", broken)
    assert run_osascript("script") is None


def test_the_mac_terminals_come_before_the_generic_fallback_on_a_mac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sys.platform", "darwin")
    names = [a.name for a in terminal_adapters(lambda: None)]
    assert names == ["herdr", "tmux", "iterm2", "terminal", "ghostty", "generic"]


def test_no_mac_terminal_is_shipped_off_a_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    assert [a.name for a in terminal_adapters(lambda: None)] == [
        "herdr",
        "tmux",
        "generic",
    ]


@pytest.mark.skipif(
    __import__("sys").platform != "darwin", reason="asks the real osascript"
)
def test_the_real_osascript_runs_a_script(tmp_path: Path) -> None:
    assert run_osascript('return "ok"') == "ok\n"
