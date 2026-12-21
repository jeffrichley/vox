"""Hotkeys: which keys mean what, as a pure state machine over key events.

The Engine's `Hotkeys` part reports raw key events (`key name`, down or up). This
module turns them into what the Daemon should do: begin a Dictation, finish it in a
`Mode`, or cancel it. Push-to-talk keys are *held*: the Dictation begins when the first
key goes down and finishes when they are all up, in the mode of the keys held. Any
other key while held cancels it (so Right Command + C still copies). The toggle chord
begins a Dictation when it is completed and finishes it when completed again.

The toggle chord may share keys with a push-to-talk key (the old default,
`right_option+space`, did): completing it then cancels the hold Dictation and takes
over, so the one flicker is the only cost. The default does not overlap.
"""

from dataclasses import dataclass
from enum import StrEnum

MODIFIERS = (
    "left_command",
    "right_command",
    "left_option",
    "right_option",
    "left_shift",
    "right_shift",
    "left_control",
    "right_control",
)
KNOWN_KEYS = frozenset((*MODIFIERS, "space", *(f"f{n}" for n in range(1, 13))))
"""The key names a chord may use; the Mac hotkeys part maps them to key codes."""
NUMBER_KEYS = frozenset("123456789")
"""Keys that pick an agent by number while the agent keys are held; never part of a chord."""


class ChordError(ValueError):
    """A chord setting that names no keys or an unknown key."""


Chord = frozenset[str]


def parse_chord(text: str) -> Chord:
    """The keys of `right_command+right_option`-style `text`."""
    keys = frozenset(part.strip() for part in text.split("+") if part.strip())
    if not keys:
        raise ChordError("A key chord needs at least one key.")
    unknown = sorted(keys - KNOWN_KEYS)
    if unknown:
        raise ChordError(f"Unknown key `{unknown[0]}`.")
    return keys


class Mode(StrEnum):
    """What a finished Dictation is for."""

    PASTE = "paste"
    PASTE_AND_ENTER = "paste_and_enter"
    AGENT = "agent"


@dataclass(frozen=True)
class Begin:
    """Start a Dictation."""


@dataclass(frozen=True)
class Finish:
    """End the Dictation and deliver it as `mode`."""

    mode: Mode


@dataclass(frozen=True)
class Cancel:
    """Drop the Dictation."""


@dataclass(frozen=True)
class AgentKeysDown:
    """The agent keys are all down: note who is in focus now."""


@dataclass(frozen=True)
class Pick:
    """A number key went down while the agent keys were held: pick agent `number`."""

    number: int


Action = Begin | Finish | Cancel | AgentKeysDown | Pick

_IDLE, _HOLD, _TOGGLED, _IGNORING = "idle", "hold", "toggled", "ignoring"


class HotkeyMachine:
    """Key events in, Dictation actions out; no OS, no time."""

    def __init__(
        self,
        *,
        paste: Chord,
        paste_and_enter: Chord,
        agent: Chord,
        toggle: Chord,
        number_keys: bool = True,
    ) -> None:
        """Build the machine for these chords; `number_keys` lets numbers pick an agent."""
        self._agent = agent
        self._numbers = number_keys
        self._holds = {
            paste: Mode.PASTE,
            paste_and_enter: Mode.PASTE_AND_ENTER,
            agent: Mode.AGENT,
        }
        self._hold_keys = frozenset().union(*self._holds)
        self._toggle = toggle
        self._pressed: set[str] = set()
        self._used: set[str] = set()
        self._phase = _IDLE

    def feed(self, key: str, down: bool) -> list[Action]:
        """The actions `key` going `down` (or up) causes."""
        if not down:
            return self._released(key)
        if key in self._pressed:  # auto-repeat
            return []
        self._pressed.add(key)
        if key in self._toggle and self._toggle <= self._pressed:
            return self._toggled()
        return self._pressed_down(key)

    def _pressed_down(self, key: str) -> list[Action]:
        if self._phase == _IDLE and key in self._hold_keys:
            self._phase, self._used = _HOLD, {key}
            return [Begin(), *self._looking()]
        if self._phase != _HOLD:
            return []
        if key in self._hold_keys:
            self._used.add(key)
            return self._looking()
        if (
            self._numbers
            and key in NUMBER_KEYS
            and frozenset(self._used) == self._agent
        ):
            return [Pick(int(key))]
        self._phase = _IGNORING
        return [Cancel()]

    def _looking(self) -> list[Action]:
        return [AgentKeysDown()] if frozenset(self._used) == self._agent else []

    def aborted(self) -> None:
        """The Begin just returned could not start; ignore keys until released."""
        self._phase = _IGNORING if self._pressed else _IDLE

    def _toggled(self) -> list[Action]:
        if self._phase == _TOGGLED:
            self._phase = _IGNORING
            return [Finish(Mode.PASTE)]
        cancel: list[Action] = [Cancel()] if self._phase == _HOLD else []
        self._phase = _TOGGLED
        return [*cancel, Begin()]

    def _released(self, key: str) -> list[Action]:
        self._pressed.discard(key)
        if self._phase == _HOLD and not self._pressed & self._hold_keys:
            self._phase = _IDLE
            mode = self._holds.get(frozenset(self._used))
            return [Finish(mode)] if mode else [Cancel()]
        if self._phase == _IGNORING and not self._pressed:
            self._phase = _IDLE
        return []
