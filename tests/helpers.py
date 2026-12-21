"""Test doubles and builders shared across test files."""

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from vox.connection import Endpoint
from vox.daemon import Daemon
from vox.engine import (
    NOTICE_SECONDS,
    AccessibilityPermissionError,
    Cue,
    Engine,
    KeyEvent,
    MicLostError,
    MicPermissionError,
)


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
    closed: int = 0
    deny: bool = False
    hears: bool = True
    """Whether real audio has arrived since `start` (a waking mic sends silence first)."""
    delay: float = 0.0
    """The mic's delivery delay: more than 0 only for a Bluetooth mic."""
    lost: bool = False
    """The mic vanished (sleep, device change): `start` fails until `recover`."""
    recovered: int = 0
    started_at: float = 0.0
    kept_for: float = 0.0
    """How long `start` to `stop` lasted, in seconds."""

    def open(self) -> None:
        if self.deny:
            raise MicPermissionError("denied")
        self.opened += 1

    def close(self) -> None:
        self.closed += 1

    def start(self) -> None:
        if self.lost:
            raise MicLostError("the mic went away")
        self.recording = True
        self.started_at = time.monotonic()

    def stop(self) -> None:
        if self.recording:
            self.kept_for = time.monotonic() - self.started_at
        self.recording = False

    def hearing(self) -> bool:
        return self.hears

    def delivery_delay(self) -> float:
        return self.delay

    def recover(self) -> None:
        if self.deny:
            raise MicPermissionError("denied")
        self.lost = False
        self.recovered += 1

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
    entered: list[bool] = field(default_factory=list)

    def paste(self, text: str, *, enter: bool = False) -> None:
        self.pasted.append(text)
        self.entered.append(enter)


@dataclass
class FakeHotkeys:
    """Keyboard stand-in: a test types with `press` and `release`."""

    on_key: KeyEvent | None = None
    deny: bool = False

    def listen(self, on_key: KeyEvent) -> None:
        if self.deny:
            raise AccessibilityPermissionError("denied")
        self.on_key = on_key

    def stop(self) -> None:
        self.on_key = None

    def press(self, key: str) -> None:
        assert self.on_key, "the Daemon is not listening"
        self.on_key(key, True)

    def release(self, key: str) -> None:
        assert self.on_key, "the Daemon is not listening"
        self.on_key(key, False)


@dataclass
class FakeDisplay:
    """Screen stand-in: records what the Daemon showed."""

    indicator_live: bool = False
    indicator_changes: list[bool] = field(default_factory=list)
    labels: list[tuple[str | None, str | None]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    notifications: list[tuple[str, str]] = field(default_factory=list)
    cues: list[Cue] = field(default_factory=list)
    closed: bool = False

    def indicator(self, live: bool) -> None:
        self.indicator_live = live
        self.indicator_changes.append(live)

    def label(self, text: str | None, detail: str | None = None) -> None:
        self.labels.append((text, detail))

    def notice(self, text: str, seconds: float = NOTICE_SECONDS) -> None:
        self.notices.append(text)

    def notify(self, title: str, text: str) -> None:
        self.notifications.append((title, text))

    def play(self, cue: Cue) -> None:
        self.cues.append(cue)

    def close(self) -> None:
        self.closed = True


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
    hotkeys: FakeHotkeys = field(default_factory=FakeHotkeys)
    display: FakeDisplay = field(default_factory=FakeDisplay)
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
            hotkeys=self.hotkeys,
            display=self.display,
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


def wait_for(condition: Callable[[], object]) -> None:
    """Wait up to 5 s for `condition`, failing the test if it never holds."""
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


def run_in_thread(fn: Callable[[], None]) -> threading.Thread:
    """Start `fn` on a daemon thread and return it."""
    thread = threading.Thread(target=fn, daemon=True)
    thread.start()
    return thread
