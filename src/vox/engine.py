"""The Engine's OS and model interfaces, and the bundle the Daemon runs on.

Each part is a Protocol so a test Daemon runs on fakes (`tests/helpers.py`) and the
Mac versions arrive in later tickets. The methods here are the smallest that let the
Daemon be built around them; tickets that need more extend the Protocol and its fake.
"""

import contextlib
import logging
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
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


class AudioIn(Protocol):
    """The microphone: opened once with the Daemon, kept open between Dictations."""

    def open(self) -> None:
        """Open the mic device; raises MicPermissionError if vox may not use it."""
        ...

    def close(self) -> None:
        """Close the mic device."""
        ...

    def start(self) -> None:
        """Begin keeping what the open mic hears, dropping anything kept before."""
        ...

    def stop(self) -> None:
        """Stop keeping what the mic hears."""
        ...

    def read(self) -> bytes:
        """The audio kept since the last read, empty if none."""
        ...


class VoiceDetector(Protocol):
    """Finds the speech in captured audio."""

    def prepare(self) -> None:
        """Load the model (downloading it on first run); called once at Daemon start."""
        ...

    def speech_only(self, audio: bytes) -> bytes:
        """`audio` with the silence cut out; empty if nobody spoke."""
        ...


class SpeechToText(Protocol):
    """Turns captured audio into text."""

    def prepare(self) -> None:
        """Load the model (downloading it on first run); called once at Daemon start."""
        ...

    def transcribe(self, audio: bytes) -> str:
        """The text spoken in `audio`."""
        ...


class SpeechOut(Protocol):
    """Speaks a Voice reply."""

    def speak(self, text: str) -> None:
        """Speak `text`."""
        ...

    def stop(self) -> None:
        """Cut speech off."""
        ...


class Paste(Protocol):
    """Types text where the cursor is."""

    def paste(self, text: str) -> None:
        """Paste `text` at the cursor."""
        ...


class Notifier(Protocol):
    """Shows the person a short notice on screen; never speaks it."""

    def notify(self, text: str) -> None:
        """Show `text`."""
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


class TerminalAdapter(Protocol):
    """One terminal: tells the Daemon which agent is in focus."""

    name: str

    def focused_agent(self) -> str | None:
        """The agent ID in focus, if any."""
        ...


class SystemNotifier:
    """On macOS a notification through `osascript`; elsewhere the notice is logged."""

    def notify(self, text: str) -> None:
        """Show `text`; a failure to show it never breaks the caller."""
        if sys.platform != "darwin":
            logger.info("notice: %s", text)
            return
        script = 'on run argv\ndisplay notification (item 1 of argv) with title "vox"\nend run'
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(  # fixed osascript command, the text is an argument
                ["osascript", "-e", script, text],
                check=False,
                timeout=5,
            )


class SystemClock:
    """The real clock; the one place the wall clock is read."""

    def now(self) -> datetime:
        """The current UTC time."""
        return datetime.now(UTC)  # noqa: TID251 - this is the injected clock itself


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
    notifier: Notifier
    harnesses: list[HarnessAdapter] = field(default_factory=list)
    terminals: list[TerminalAdapter] = field(default_factory=list)

    @classmethod
    def default(cls) -> "Engine":
        """The real Engine: clock, mic, voice detection and speech-to-text; rest unbuilt."""
        # Imported here so the real parts' libraries load only when the Engine is built.
        from vox.audio import SoundDeviceAudioIn  # noqa: PLC0415
        from vox.connection import vox_home  # noqa: PLC0415
        from vox.speech import SherpaSpeechToText, SherpaVoiceDetector  # noqa: PLC0415

        unbuilt = _Unbuilt()
        models = vox_home() / "models"
        return cls(
            clock=SystemClock(),
            audio_in=SoundDeviceAudioIn(),
            voice_detector=SherpaVoiceDetector(models),
            speech_to_text=SherpaSpeechToText(models),
            speech_out=unbuilt,  # type: ignore[arg-type]  # placeholder until built
            paste=unbuilt,  # type: ignore[arg-type]  # placeholder until built
            notifier=SystemNotifier(),
        )
