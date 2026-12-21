"""tmux, as a Terminal adapter: the focused client's pane, inside any terminal."""

import os
from collections.abc import Callable
from pathlib import Path

from vox.engine import Focus
from vox.terminal_query import run_query


def tmux_servers() -> list[str]:
    """The names of the tmux servers on this machine, the default one first."""
    if not hasattr(os, "getuid"):  # tmux does not run on Windows
        return ["default"]
    root = Path(os.environ.get("TMUX_TMPDIR") or "/tmp") / f"tmux-{os.getuid()}"
    try:
        names = sorted(p.name for p in root.iterdir() if p.is_socket())
    except OSError:
        return ["default"]
    return ["default", *[n for n in names if n != "default"]] if names else ["default"]


class TmuxTerminal:
    """The pane tmux's focused client shows.

    tmux marks a client `focused` only when its terminal reports focus events, so
    this needs `set -g focus-events on` in the person's tmux config; without it no
    client is ever focused and the adapter says nothing. It works inside any
    terminal, because the outer terminal's own focus is what tmux is told.
    """

    name = "tmux"

    def __init__(
        self,
        query: Callable[[list[str]], str | None] = run_query,
        servers: Callable[[], list[str]] = tmux_servers,
    ) -> None:
        """Build on `query` (runs a command) and `servers` (the tmux server names)."""
        self._query = query
        self._servers = servers

    def focused(self) -> Focus | None:
        """The focused client's pane and its tty, or None if no client is focused."""
        for server in self._servers():
            focus = self._focus_on(["tmux", "-L", server])
            if focus is not None:
                return focus
        return None

    def _focus_on(self, tmux: list[str]) -> Focus | None:
        clients = self._query(
            [*tmux, "list-clients", "-F", "#{client_tty} #{client_flags}"]
        )
        client = _focused_client(clients or "")
        if client is None:
            return None
        pane = self._query(
            [
                *tmux,
                "display-message",
                "-c",
                client,
                "-p",
                "#{pane_id} #{pane_tty} #{pane_pid}",
            ]
        )
        fields = (pane or "").split()
        if len(fields) != 3:  # noqa: PLR2004 - pane, tty, pid
            return None
        pane_id, tty, pid = fields
        return Focus(
            kind=self.name,
            pane_id=pane_id,
            tty=tty,
            pid=int(pid) if pid.isdigit() else None,
        )


def _focused_client(listing: str) -> str | None:
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 2 and "focused" in fields[1].split(","):  # noqa: PLR2004
            return fields[0]
    return None
