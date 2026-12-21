"""Paste at the cursor by borrowing the clipboard, then giving it back.

The OS parts are two small interfaces (`Clipboard`, `Keystrokes`) so the sequence that
matters (put the text on the clipboard, press the paste key, restore what the person
had copied unless they copied something since) is tested without a Mac. The Mac
versions are in `vox.mac`.
"""

import threading
import time
from collections.abc import Callable
from typing import Protocol

RESTORE_AFTER_SECONDS = 0.4
"""How long the app has to read the pasted text before the old clipboard returns."""
ENTER_AFTER_SECONDS = 0.06
"""A terminal takes the paste before it takes the Return that follows."""


class Clipboard(Protocol):
    """The system clipboard."""

    def snapshot(self) -> object:
        """Everything on the clipboard, of every type, to give back later."""
        ...

    def put_text(self, text: str) -> int:
        """Replace the clipboard with `text`; returns its change count."""
        ...

    def restore(self, snapshot: object) -> None:
        """Put a `snapshot` back."""
        ...

    def change_count(self) -> int:
        """Counts every change to the clipboard, by anyone."""
        ...


class Keystrokes(Protocol):
    """Keys vox presses on the person's behalf."""

    def press_paste(self) -> None:
        """Press the paste shortcut."""
        ...

    def press_enter(self) -> None:
        """Press Return."""
        ...


def _later(seconds: float, fn: Callable[[], None]) -> None:  # pragma: no cover
    timer = threading.Timer(seconds, fn)
    timer.daemon = True
    timer.start()


class ClipboardPaste:
    """The Engine's `Paste` part, built on a clipboard and keystrokes."""

    def __init__(
        self,
        clipboard: Clipboard,
        keystrokes: Keystrokes,
        pause: Callable[[float], None] = time.sleep,
        schedule: Callable[[float, Callable[[], None]], None] = _later,
    ) -> None:
        """Paste through `clipboard` and `keystrokes`; `pause` and `schedule` are the clock."""
        self._clipboard = clipboard
        self._keystrokes = keystrokes
        self._pause = pause
        self._schedule = schedule

    def paste(self, text: str, *, enter: bool = False) -> None:
        """Paste `text` at the cursor, then Return if `enter`; the clipboard comes back."""
        saved = self._clipboard.snapshot()
        mine = self._clipboard.put_text(text)
        self._keystrokes.press_paste()
        if enter:
            self._pause(ENTER_AFTER_SECONDS)
            self._keystrokes.press_enter()

        def restore() -> None:
            # The person copied something since: theirs wins.
            if self._clipboard.change_count() == mine:
                self._clipboard.restore(saved)

        self._schedule(RESTORE_AFTER_SECONDS, restore)
