import json
import os
from pathlib import Path

import pytest

from vox.engine import Focus
from vox.settings import Adapters
from vox.terminal_herdr import HERDR_BUNDLE_ID, HerdrTerminal
from vox.terminal_tmux import TmuxTerminal, tmux_servers
from vox.terminals import terminal_adapters

RECORDED = Path(__file__).parent / "recorded"
HERDR_STATUS = (RECORDED / "herdr_status.json").read_text()
TMUX_CLIENTS = (RECORDED / "tmux_list_clients.txt").read_text()
TMUX_PANE = (RECORDED / "tmux_display_message.txt").read_text()


class Commands:
    """Stands in for running a terminal's tool: answers each command from a table."""

    def __init__(self, answers: dict[str, str | None]) -> None:
        self.answers = answers
        self.asked: list[list[str]] = []

    def __call__(self, command: list[str]) -> str | None:
        self.asked.append(command)
        for verb, answer in self.answers.items():
            if verb in command:
                return answer
        return None


def herdr(status: str | None, front: str | None = HERDR_BUNDLE_ID) -> HerdrTerminal:
    return HerdrTerminal(lambda: front, Commands({"status": status}))


def test_herdr_reports_the_terminal_its_status_names_as_the_agent() -> None:
    assert herdr(HERDR_STATUS).focused() == Focus(kind="herdr", pane_id="t10")


def test_herdr_says_nothing_when_its_window_is_not_in_front_and_asks_nothing() -> None:
    commands = Commands({"status": HERDR_STATUS})
    terminal = HerdrTerminal(lambda: "com.apple.Terminal", commands)
    assert terminal.focused() is None
    assert commands.asked == []


def test_herdr_says_nothing_when_the_front_app_is_unknown() -> None:
    assert herdr(HERDR_STATUS, front=None).focused() is None


def test_herdr_says_nothing_when_its_status_fails_or_is_not_json() -> None:
    assert herdr(None).focused() is None
    assert herdr("not json").focused() is None


def test_herdr_says_nothing_when_no_agent_is_in_focus() -> None:
    no_agent = json.dumps({**json.loads(HERDR_STATUS), "agent": None})
    assert herdr(no_agent).focused() is None
    assert herdr(json.dumps({"errors": []})).focused() is None
    assert herdr(json.dumps(["unexpected"])).focused() is None


def tmux(clients: str | None, pane: str | None = TMUX_PANE) -> TmuxTerminal:
    commands = Commands({"list-clients": clients, "display-message": pane})
    return TmuxTerminal(commands, lambda: ["default"])


def test_tmux_reports_the_focused_clients_pane_and_tty() -> None:
    assert tmux(TMUX_CLIENTS).focused() == Focus(
        kind="tmux", pane_id="%1", tty="/dev/ttys004", pid=48479
    )


def test_tmux_asks_for_the_pane_of_the_focused_client_by_its_tty() -> None:
    commands = Commands({"list-clients": TMUX_CLIENTS, "display-message": TMUX_PANE})
    TmuxTerminal(commands, lambda: ["default"]).focused()
    assert commands.asked[-1][-3:-1] == ["/dev/ttys005", "-p"]


def test_tmux_picks_the_focused_client_among_several() -> None:
    clients = "/dev/ttys001 attached,UTF-8\n/dev/ttys002 attached,focused,UTF-8\n"
    commands = Commands({"list-clients": clients, "display-message": TMUX_PANE})
    TmuxTerminal(commands, lambda: ["default"]).focused()
    assert "/dev/ttys002" in commands.asked[-1]


def test_tmux_says_nothing_when_no_client_is_focused() -> None:
    """With `focus-events` off, or the window in the background, no client is `focused`."""
    unfocused = TMUX_CLIENTS.replace("focused,", "")
    assert tmux(unfocused).focused() is None


def test_tmux_says_nothing_with_no_server_or_no_clients() -> None:
    assert tmux(None).focused() is None
    assert tmux("").focused() is None


def test_tmux_says_nothing_when_the_pane_cannot_be_read() -> None:
    assert tmux(TMUX_CLIENTS, pane=None).focused() is None
    assert tmux(TMUX_CLIENTS, pane="garbled").focused() is None


def test_tmux_asks_each_server_until_one_has_a_focused_client() -> None:
    def query(command: list[str]) -> str | None:
        if command[2] == "work":
            return TMUX_CLIENTS if "list-clients" in command else TMUX_PANE
        return None

    terminal = TmuxTerminal(query, lambda: ["default", "work"])
    assert terminal.focused() == Focus(
        kind="tmux", pane_id="%1", tty="/dev/ttys004", pid=48479
    )


def test_herdr_and_tmux_come_before_the_generic_fallback_and_can_be_turned_off() -> (
    None
):
    names = [t.name for t in terminal_adapters(lambda: None)]
    assert names[-1] == "generic"
    assert {"herdr", "tmux"} <= set(names)
    off = Adapters.model_validate({"herdr": False, "tmux": False})
    assert not off.is_enabled("herdr")
    assert not off.is_enabled("tmux")
    assert Adapters().is_enabled("herdr")


def test_with_no_tmux_socket_folder_only_the_default_server_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path / "missing"))
    assert tmux_servers() == ["default"]
    (tmp_path / f"tmux-{os.getuid() if hasattr(os, 'getuid') else 0}").mkdir()
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    assert tmux_servers() == ["default"]
