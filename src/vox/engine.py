"""The Engine's OS and model interfaces, and the bundle the Daemon runs on.

Each part is a Protocol so a test Daemon runs on fakes (`tests/helpers.py`) and the
Mac versions arrive in later tickets. The methods here are the smallest that let the
Daemon be built around them; tickets that need more extend the Protocol and its fake.
"""

import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from vox.agents import Agent
from vox.protocol import InboxMessage

logger = logging.getLogger("vox.engine")


class Clock(Protocol):
    """The time; injected so lifetimes and timeouts are testable."""

    def now(self) -> datetime:
        """The current time, timezone-aware."""
        ...


SAMPLE_RATE = 16_000
"""Audio crossing the Engine's interfaces is 16-bit little-endian mono PCM at this rate."""


class MicPermissionError(Exception):
    """The mic could not be opened because vox may not use it."""


class MicLostError(Exception):
    """The open mic went away: the Mac slept or the input device changed."""


class AudioIn(Protocol):
    """The microphone: opened once with the Daemon, kept open between Dictations."""

    def open(self) -> None:
        """Open the mic device; raises MicPermissionError if vox may not use it."""
        ...

    def close(self) -> None:
        """Close the mic device."""
        ...

    def start(self) -> None:
        """Begin keeping what the open mic hears, dropping anything kept before.

        Raises MicLostError if the mic went away since it was opened.
        """
        ...

    def stop(self) -> None:
        """Stop keeping what the mic hears."""
        ...

    def read(self) -> bytes:
        """The audio kept since the last read, empty if none."""
        ...

    def hearing(self) -> bool:
        """Whether real audio, not silence, has arrived since `start`.

        A Bluetooth mic sends 0.3 to 0.5 s of silence while it wakes.
        """
        ...

    def delivery_delay(self) -> float:
        """Seconds the mic still delivers audio after a key release.

        More than 0 only for a Bluetooth mic: read from macOS or measured once per
        device. Other mics return 0.
        """
        ...

    def recover(self) -> None:
        """Reopen the audio system and the mic after sleep or a device change.

        Raises MicPermissionError if no mic can be opened.
        """
        ...


class SpeechSegmenter(Protocol):
    """Cuts audio into speech segments as it arrives, one Dictation's worth."""

    def feed(self, audio: bytes) -> list[bytes]:
        """The speech segments that `audio` completed (a pause followed them), in order."""
        ...

    def finish(self) -> list[bytes]:
        """The speech still open when the audio ends, empty if nobody was speaking."""
        ...


class VoiceDetector(Protocol):
    """Finds the speech in captured audio."""

    def prepare(self) -> None:
        """Load the model (downloading it on first run); called once at Daemon start."""
        ...

    def speech_only(self, audio: bytes) -> bytes:
        """`audio` with the silence cut out; empty if nobody spoke."""
        ...

    def has_speech(self, audio: bytes) -> bool:
        """Whether someone speaks in `audio`, a window of about half a second or more."""
        ...

    def segmenter(self) -> SpeechSegmenter:
        """A new segmenter for one Dictation, fed while the key is held."""
        ...


class SpeechToText(Protocol):
    """Turns captured audio into text."""

    def prepare(self) -> None:
        """Load the model (downloading it on first run); called once at Daemon start."""
        ...

    def transcribe(self, audio: bytes) -> str:
        """The text spoken in `audio`."""
        ...


class SpeechError(Exception):
    """A reply could not be spoken: no speech program, no voice, or it failed."""


class SpeechOut(Protocol):
    """Speaks a Voice reply. Swappable: the real one runs Pocket TTS's Rust program."""

    def prepare(self, voice: str) -> None:
        """Get the speech program and `voice` ready, downloading what is missing.

        `voice` is a stock name or the path of a saved voice file. Called at Daemon
        start and when the voice changes, so the first play is not slow. Raises
        SpeechError if the program cannot run here.
        """
        ...

    def speak(self, text: str, voice: str) -> None:
        """Speak `text` in `voice`, returning when it ends or `stop` cuts it off.

        Called on a worker thread. Raises SpeechError if it could not speak.
        """
        ...

    def stop(self) -> None:
        """Cut speech off at once; safe from any thread, and with nothing playing."""
        ...

    def close(self) -> None:
        """Shut the speech program down."""
        ...


class Paste(Protocol):
    """Types text where the cursor is."""

    def paste(self, text: str, *, enter: bool = False) -> None:
        """Paste `text` at the cursor, then press Return if `enter`."""
        ...


class AccessibilityPermissionError(Exception):
    """The hotkeys could not listen because vox may not watch the keyboard."""


KeyEvent = Callable[[str, bool], None]
"""Called with a key's name (see `vox.hotkeys.KNOWN_KEYS`) and whether it went down."""


class Hotkeys(Protocol):
    """The keyboard, watched for the keys Dictation uses; it never blocks or swallows a key."""

    def listen(self, on_key: KeyEvent) -> None:
        """Report every key going down or up to `on_key` until `stop`.

        `on_key` may be called from any thread and returns at once. Raises
        AccessibilityPermissionError if vox may not watch the keyboard.
        """
        ...

    def stop(self) -> None:
        """Stop reporting keys."""
        ...


class Cue(StrEnum):
    """A short sound that tells the person something."""

    START = "start"
    """The mic just went live."""


NOTICE_SECONDS = 2.5
"""How long an on-screen notice stays by default."""


class Display(Protocol):
    """Everything vox shows or sounds outside a terminal; v1 has no app, so it is here.

    One interface for every ticket that needs the screen: the mic indicator, the
    target label, a transient notice and a system notification. All methods return at
    once and are safe to call from any thread.
    """

    def indicator(self, live: bool) -> None:
        """Show (or hide) the recording indicator; shown whenever the mic is live."""
        ...

    def label(self, text: str | None, detail: str | None = None) -> None:
        """Show who the next Dictation goes to, with an optional `detail` line; None clears."""
        ...

    def notice(self, text: str, seconds: float = NOTICE_SECONDS) -> None:
        """Show `text` on screen for `seconds`."""
        ...

    def notify(self, title: str, text: str) -> None:
        """Post a system notification that stays in the notification list."""
        ...

    def play(self, cue: Cue) -> None:
        """Play the sound for `cue`."""
        ...

    def close(self) -> None:
        """Take everything down."""
        ...


class HarnessAdapter(Protocol):
    """One agent harness: registers its sessions and delivers Inbox messages to them.

    The core reads the flags and never branches on `name`, which only matches an
    agent's `harness` to its adapter. A pull-style harness (Claude Code's hook runs
    the waiting call `vox inbox --wait`) sets `wait_only`: the core never calls
    `deliver`, the message waits in the Inbox for the pull.
    """

    name: str
    wakes_idle: bool
    """A pushed message wakes a session that is idle."""
    mid_turn: bool
    """A pushed message reaches a session that is working, without stopping it."""
    wait_only: bool
    """The harness only pulls: the session reads its Inbox with the waiting call."""

    def register(self, agent: Agent) -> None:
        """A session of this harness registered (or resumed)."""
        ...

    def unregister(self, agent: Agent) -> None:
        """A session of this harness closed."""
        ...

    def deliver(self, agent: Agent, message: InboxMessage) -> bool:
        """Push `message` to the session; True if the harness took it.

        On False the message stays in the Inbox for the session to pull.
        """
        ...


@dataclass(frozen=True)
class Focus:
    """What a terminal says is in focus; the Daemon joins it to an agent.

    Each field is what that terminal can tell, `None` for what it cannot.
    """

    kind: str
    """The terminal's name, or `app` when only the front app is known."""
    pane_id: str | None = None
    """The focused pane's ID, as the terminal names it (also in the agent's env)."""
    tty: str | None = None
    """The tty of the focused pane."""
    pid: int | None = None
    """A process the focus belongs to: the pane's, or the front app's."""
    folder: str | None = None
    """The focused pane's working folder, for a terminal that tells no tty."""


class TerminalAdapter(Protocol):
    """One terminal: tells the Daemon what is in focus, so it can find the agent."""

    name: str

    def focused(self) -> Focus | None:
        """What is in focus now, or None if this terminal is not the front one.

        Asked only when the agent keys go down; may block briefly. The first
        adapter to answer decides: later ones are not asked.
        """
        ...


class Processes(Protocol):
    """The machine's processes, to tell which app an agent runs under."""

    def lineage(self, pid: int) -> list[int]:
        """`pid` then its parent, its parent's parent and so on up."""
        ...


class SystemClock:
    """The real clock; the one place the wall clock is read."""

    def now(self) -> datetime:
        """The current UTC time."""
        return datetime.now(UTC)  # noqa: TID251 - this is the injected clock itself


class NoProcesses:
    """Processes on an OS vox cannot walk: every process stands alone."""

    def lineage(self, pid: int) -> list[int]:
        """Just `pid`."""
        return [pid]


class NoHotkeys:
    """Hotkeys on an OS vox has no keyboard watcher for yet: listens to nothing."""

    def listen(self, on_key: KeyEvent) -> None:
        """Listen to nothing."""

    def stop(self) -> None:
        """Nothing to stop."""


class NoDisplay:
    """A display on an OS vox has no screen output for yet: notices are only logged."""

    def indicator(self, live: bool) -> None:
        """Show nothing."""

    def label(self, text: str | None, detail: str | None = None) -> None:
        """Show nothing."""

    def notice(self, text: str, seconds: float = NOTICE_SECONDS) -> None:  # noqa: ARG002 - no screen to time it on
        """Log the notice, there being no screen."""
        logger.info("notice: %s", text)

    def notify(self, title: str, text: str) -> None:
        """Log the notification, there being no screen."""
        logger.info("notification: %s: %s", title, text)

    def play(self, cue: Cue) -> None:
        """Play nothing."""

    def close(self) -> None:
        """Nothing to take down."""


class _Unbuilt:
    """Stand-in for a part whose real implementation has not been built yet."""

    def __getattr__(self, name: str) -> object:
        raise NotImplementedError(f"vox cannot do `{name}` yet")


@dataclass
class Engine:
    """Everything the Daemon runs on; no state across Dictations."""

    clock: Clock
    audio_in: AudioIn
    voice_detector: VoiceDetector
    speech_to_text: SpeechToText
    speech_out: SpeechOut
    paste: Paste
    hotkeys: Hotkeys
    display: Display
    harnesses: list[HarnessAdapter] = field(default_factory=list)
    terminals: list[TerminalAdapter] = field(default_factory=list)
    """In asking order: specific terminals first, the generic fallback last."""
    processes: Processes = field(default_factory=NoProcesses)

    @classmethod
    def default(cls) -> "Engine":
        """The real Engine: clock, mic, voice detection, speech-to-text and speech output."""
        # Imported here so the real parts' libraries load only when the Engine is built.
        from vox.adapters import harness_adapters  # noqa: PLC0415
        from vox.audio import SoundDeviceAudioIn  # noqa: PLC0415
        from vox.connection import vox_home  # noqa: PLC0415
        from vox.pocket import PocketSpeechOut  # noqa: PLC0415
        from vox.processes import PsProcesses  # noqa: PLC0415
        from vox.speech import SherpaSpeechToText, SherpaVoiceDetector  # noqa: PLC0415
        from vox.terminals import terminal_adapters  # noqa: PLC0415

        unbuilt = _Unbuilt()
        models = vox_home() / "models"
        hotkeys: Hotkeys = NoHotkeys()
        display: Display = NoDisplay()
        paste: Paste = unbuilt  # type: ignore[assignment]  # nothing to paste with off the Mac
        front_pid: Callable[[], int | None] = lambda: None  # noqa: E731 - no front app known off the Mac
        front_bundle: Callable[[], str | None] = lambda: None  # noqa: E731
        if sys.platform == "darwin":
            from vox.mac import (  # noqa: PLC0415
                MacClipboard,
                MacDisplay,
                MacHotkeys,
                MacKeystrokes,
                mac_front_bundle,
                mac_front_pid,
            )
            from vox.paste import ClipboardPaste  # noqa: PLC0415

            hotkeys, display = MacHotkeys(), MacDisplay()
            front_pid, front_bundle = mac_front_pid, mac_front_bundle
            paste = ClipboardPaste(MacClipboard(), MacKeystrokes())
        return cls(
            clock=SystemClock(),
            audio_in=SoundDeviceAudioIn(),
            voice_detector=SherpaVoiceDetector(models),
            speech_to_text=SherpaSpeechToText(models),
            speech_out=PocketSpeechOut(vox_home() / "speech"),
            paste=paste,
            hotkeys=hotkeys,
            display=display,
            harnesses=harness_adapters(),
            terminals=terminal_adapters(front_pid, front_bundle),
            processes=PsProcesses(),
        )
