"""The Terminal adapters vox ships, listed in one place, and the generic fallback."""

import sys
from collections.abc import Callable

from vox.engine import Focus, TerminalAdapter
from vox.terminal_herdr import HerdrTerminal
from vox.terminal_tmux import TmuxTerminal


class GenericTerminal:
    """The fallback for any terminal: knows the front app, not the pane.

    The Daemon joins the app's process to the agents running under it, so with one
    agent under that app it is the agent in focus; with several, routing falls to
    its other rules.
    """

    name = "generic"

    def __init__(self, front_pid: Callable[[], int | None]) -> None:
        """Build on `front_pid`, which returns the front app's process ID if known."""
        self._front_pid = front_pid

    def focused(self) -> Focus | None:
        """The front app, or None if it is not known."""
        pid = self._front_pid()
        return None if pid is None else Focus(kind="app", pid=pid)


def terminal_adapters(
    front_pid: Callable[[], int | None],
    front_bundle: Callable[[], str | None] = lambda: None,
) -> list[TerminalAdapter]:
    """Every Terminal adapter vox ships, specific ones first; adding one is one line here."""
    specific: list[TerminalAdapter] = [HerdrTerminal(front_bundle), TmuxTerminal()]
    if sys.platform == "darwin":
        from vox.mac_terminals import (  # noqa: PLC0415
            AppleTerminal,
            GhosttyTerminal,
            ITermTerminal,
        )

        specific += [ITermTerminal(), AppleTerminal(), GhosttyTerminal()]
    return [*specific, GenericTerminal(front_pid)]
