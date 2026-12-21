"""herdr, as a Terminal adapter: the agent in focus from `herdr-app status`."""

import json
from collections.abc import Callable

from vox.engine import Focus
from vox.terminal_query import run_query

HERDR_BUNDLE_ID = "dev.herdr.app"
"""The bundle ID of herdr's window; it is in focus only while this app is in front."""


class HerdrTerminal:
    """herdr's focused agent, named by the terminal ID the agent has in `HC_TERMINAL_ID`.

    herdr panes report `TERM_PROGRAM=ghostty`, so this adapter sits before any that
    goes by that variable. It answers only while herdr's window is the front app.
    """

    name = "herdr"

    def __init__(
        self,
        front_bundle: Callable[[], str | None],
        query: Callable[[list[str]], str | None] = run_query,
    ) -> None:
        """Build on `front_bundle` (the front app's bundle ID) and `query` (runs a command)."""
        self._front_bundle = front_bundle
        self._query = query

    def focused(self) -> Focus | None:
        """The terminal herdr has in focus, or None if herdr is not the front app."""
        if self._front_bundle() != HERDR_BUNDLE_ID:
            return None
        output = self._query(["herdr-app", "status"])
        if output is None:
            return None
        try:
            status = json.loads(output)
        except json.JSONDecodeError:
            return None
        agent = status.get("agent") if isinstance(status, dict) else None
        if not isinstance(agent, str) or not agent:
            return None
        return Focus(kind=self.name, pane_id=agent)
