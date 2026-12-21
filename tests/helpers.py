"""Test doubles and builders shared across test files."""

import asyncio
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from vox.connection import Endpoint
from vox.daemon import Daemon
from vox.engine import Engine, MicPermissionError


@dataclass
class FakeClock:
    """A clock that only moves when a test moves it."""

    current: datetime = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


@dataclass
class FakeAudioIn:
    """Mic stand-in: yields the chunks a test queued."""

    chunks: list[bytes] = field(default_factory=list)
    recording: bool = False
    opened: int = 0
    deny: bool = False

    def open(self) -> None:
        if self.deny:
            raise MicPermissionError("denied")
        self.opened += 1

    def close(self) -> None:
        pass

    def start(self) -> None:
        self.recording = True

    def stop(self) -> None:
        self.recording = False

    def read(self) -> bytes:
        return self.chunks.pop(0) if self.chunks else b""


@dataclass
class FakeVoiceDetector:
    """Voice detection stand-in: passes audio through, or finds none if `silent`."""

    silent: bool = False
    prepared: int = 0

    def prepare(self) -> None:
        self.prepared += 1

    def speech_only(self, audio: bytes) -> bytes:
        return b"" if self.silent else audio


@dataclass
class FakeSpeechToText:
    """Speech-to-text stand-in: returns the text a test set."""

    text: str = ""
    prepared: int = 0
    heard: list[bytes] = field(default_factory=list)

    def prepare(self) -> None:
        self.prepared += 1

    def transcribe(self, audio: bytes) -> str:
        self.heard.append(audio)
        return self.text


@dataclass
class FakeSpeechOut:
    """Speech output stand-in: records what was spoken."""

    spoken: list[str] = field(default_factory=list)

    def speak(self, text: str) -> None:
        self.spoken.append(text)

    def stop(self) -> None:
        pass


@dataclass
class FakePaste:
    """Paste stand-in: records what was pasted."""

    pasted: list[str] = field(default_factory=list)

    def paste(self, text: str) -> None:
        self.pasted.append(text)


@dataclass
class FakeNotifier:
    """Notifier stand-in: records the notices shown."""

    shown: list[str] = field(default_factory=list)

    def notify(self, text: str) -> None:
        self.shown.append(text)


@dataclass
class FakeHarnessAdapter:
    """Harness adapter stand-in: records what it was asked to deliver."""

    name: str = "fake-harness"
    delivered: list[tuple[str, str]] = field(default_factory=list)

    def deliver(self, agent_id: str, text: str) -> None:
        self.delivered.append((agent_id, text))


@dataclass
class FakeTerminalAdapter:
    """Terminal adapter stand-in: reports the focused agent a test set."""

    name: str = "fake-terminal"
    focused: str | None = None

    def focused_agent(self) -> str | None:
        return self.focused


@dataclass
class FakeEngine:
    """Every Engine part faked, with the fakes exposed for a test to steer."""

    clock: FakeClock = field(default_factory=FakeClock)
    audio_in: FakeAudioIn = field(default_factory=FakeAudioIn)
    voice_detector: FakeVoiceDetector = field(default_factory=FakeVoiceDetector)
    speech_to_text: FakeSpeechToText = field(default_factory=FakeSpeechToText)
    speech_out: FakeSpeechOut = field(default_factory=FakeSpeechOut)
    paste: FakePaste = field(default_factory=FakePaste)
    notifier: FakeNotifier = field(default_factory=FakeNotifier)
    harness: FakeHarnessAdapter = field(default_factory=FakeHarnessAdapter)
    terminal: FakeTerminalAdapter = field(default_factory=FakeTerminalAdapter)

    def engine(self) -> Engine:
        return Engine(
            clock=self.clock,
            audio_in=self.audio_in,
            voice_detector=self.voice_detector,
            speech_to_text=self.speech_to_text,
            speech_out=self.speech_out,
            paste=self.paste,
            notifier=self.notifier,
            harnesses=[self.harness],
            terminals=[self.terminal],
        )


class DaemonThread:
    """A real Daemon on a background thread, on the suite's private endpoint."""

    def __init__(self, home: Path, fakes: FakeEngine) -> None:
        self.fakes = fakes
        self.daemon = Daemon(fakes.engine(), Endpoint.for_home(home), poll_seconds=0.02)
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        asyncio.run(self.daemon.serve(on_ready=self._ready.set))

    def start(self) -> None:
        self._thread.start()
        if not self._ready.wait(timeout=10):  # pragma: no cover
            raise TimeoutError("test Daemon did not start")

    def stop(self) -> None:
        if not self._thread.is_alive():
            return
        self.daemon.stop()
        self._thread.join(timeout=10)


def run_in_thread(fn: Callable[[], None]) -> threading.Thread:
    """Start `fn` on a daemon thread and return it."""
    thread = threading.Thread(target=fn, daemon=True)
    thread.start()
    return thread
