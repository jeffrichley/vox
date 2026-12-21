"""The Engine's OS and model interfaces, and the bundle the Daemon runs on.

Each part is a Protocol so a test Daemon runs on fakes (`tests/helpers.py`) and the
Mac versions arrive in later tickets. The methods here are the smallest that let the
Daemon be built around them; tickets that need more extend the Protocol and its fake.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """The time; injected so lifetimes and timeouts are testable."""

    def now(self) -> datetime:
        """The current time, timezone-aware."""
        ...


class AudioIn(Protocol):
    """The microphone."""

    def start(self) -> None:
        """Begin capturing."""
        ...

    def stop(self) -> None:
        """Stop capturing."""
        ...

    def read(self) -> bytes:
        """The next captured chunk, empty if none."""
        ...


class SpeechToText(Protocol):
    """Turns captured audio into text."""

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


class HarnessAdapter(Protocol):
    """One agent harness: delivers Inbox messages to its sessions."""

    name: str

    def deliver(self, agent_id: str, text: str) -> None:
        """Deliver `text` to the agent's session."""
        ...


class TerminalAdapter(Protocol):
    """One terminal: tells the Daemon which agent is in focus."""

    name: str

    def focused_agent(self) -> str | None:
        """The agent ID in focus, if any."""
        ...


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
    speech_to_text: SpeechToText
    speech_out: SpeechOut
    paste: Paste
    harnesses: list[HarnessAdapter] = field(default_factory=list)
    terminals: list[TerminalAdapter] = field(default_factory=list)

    @classmethod
    def default(cls) -> "Engine":
        """The real Engine: real clock, the other parts unbuilt until their tickets."""
        unbuilt = _Unbuilt()
        return cls(
            clock=SystemClock(),
            audio_in=unbuilt,  # type: ignore[arg-type]  # placeholder until built
            speech_to_text=unbuilt,  # type: ignore[arg-type]  # placeholder until built
            speech_out=unbuilt,  # type: ignore[arg-type]  # placeholder until built
            paste=unbuilt,  # type: ignore[arg-type]  # placeholder until built
        )
