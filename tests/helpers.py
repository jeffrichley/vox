"""Test doubles and builders shared across test files."""

import asyncio
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from vox.agents import Agent
from vox.cli import app
from vox.connection import Endpoint
from vox.daemon import Daemon
from vox.engine import (
    NOTICE_SECONDS,
    AccessibilityPermissionError,
    Cue,
    Engine,
    Focus,
    KeyEvent,
    MicLostError,
    MicPermissionError,
    SpeechError,
)
from vox.protocol import InboxMessage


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
    is_open: bool = False

    def open(self) -> None:
        if self.deny:
            raise MicPermissionError("denied")
        self.opened += 1
        self.is_open = True

    def close(self) -> None:
        self.closed += 1
        self.is_open = False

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


class FakeSegmenter:
    """Cuts a segment at the end of each fed chunk if `cut_each_chunk`, else only at the end."""

    def __init__(self, detector: "FakeVoiceDetector") -> None:
        self._detector = detector
        self._open = b""

    def feed(self, audio: bytes) -> list[bytes]:
        self._open += audio
        if self._detector.silent or not self._detector.cut_each_chunk:
            return []
        segment, self._open = self._open, b""
        return [segment]

    def finish(self) -> list[bytes]:
        segment, self._open = self._open, b""
        return [] if self._detector.silent or not segment else [segment]


@dataclass
class FakeVoiceDetector:
    """Voice detection stand-in: passes audio through, or finds none if `silent`."""

    silent: bool = False
    cut_each_chunk: bool = False
    """Whether each chunk heard ends a speech segment (a pause after it)."""
    prepared: int = 0

    def prepare(self) -> None:
        self.prepared += 1

    def segmenter(self) -> FakeSegmenter:
        return FakeSegmenter(self)

    def speech_only(self, audio: bytes) -> bytes:
        return b"" if self.silent else audio

    def has_speech(self, audio: bytes) -> bool:
        """Speech is any non-zero byte, so a test sends SPEECH or QUIET chunks."""
        return not self.silent and any(audio)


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
    """Speech output stand-in: records what was spoken and in which voice.

    `hold` makes `speak` wait until `release()` or `stop()`, so a test can act while
    a reply "plays"; `fail` makes it raise like a program that could not speak.
    """

    spoken: list[tuple[str, str]] = field(default_factory=list)
    prepared: list[str] = field(default_factory=list)
    stops: int = 0
    closed: bool = False
    fail: str | None = None
    hold: bool = False
    mic_closed_while_speaking: list[bool] = field(default_factory=list)
    _release: threading.Event = field(default_factory=threading.Event)
    _mic: "FakeAudioIn | None" = None

    @property
    def texts(self) -> list[str]:
        return [text for text, _ in self.spoken]

    def prepare(self, voice: str) -> None:
        self.prepared.append(voice)

    def speak(self, text: str, voice: str) -> None:
        if self.fail:
            raise SpeechError(self.fail)
        self.spoken.append((text, voice))
        if self._mic is not None:
            self.mic_closed_while_speaking.append(not self._mic.is_open)
        if self.hold:
            self._release.wait(timeout=10)

    def release(self) -> None:
        self._release.set()

    def stop(self) -> None:
        self.stops += 1
        self._release.set()

    def close(self) -> None:
        self.closed = True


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
    """Harness adapter stand-in: records what it was asked to do.

    Set `wait_only` for a pull-style harness (the core never calls `deliver`),
    `accept` False for a push the harness refuses, `crash` for one that raises.
    """

    name: str = "fake_harness"
    wakes_idle: bool = True
    mid_turn: bool = False
    wait_only: bool = False
    accept: bool = True
    crash: bool = False
    registered: list[Agent] = field(default_factory=list)
    unregistered: list[Agent] = field(default_factory=list)
    delivered: list[tuple[Agent, InboxMessage]] = field(default_factory=list)

    def register(self, agent: Agent) -> None:
        self.registered.append(agent)

    def unregister(self, agent: Agent) -> None:
        self.unregistered.append(agent)

    def deliver(self, agent: Agent, message: InboxMessage) -> bool:
        self.delivered.append((agent, message))
        if self.crash:
            raise RuntimeError("harness is down")
        return self.accept


@dataclass
class FakeTerminalAdapter:
    """Terminal adapter stand-in: reports the focus a test set (None: not the front one)."""

    name: str = "fake-terminal"
    focus: Focus | None = None
    crash: bool = False
    asked: int = 0

    def focused(self) -> Focus | None:
        self.asked += 1
        if self.crash:
            raise RuntimeError("terminal is down")
        return self.focus


@dataclass
class FakeProcesses:
    """Process tree stand-in: a test says each process's parents."""

    parents: dict[int, list[int]] = field(default_factory=dict)

    def lineage(self, pid: int) -> list[int]:
        return [pid, *self.parents.get(pid, [])]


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
    processes: FakeProcesses = field(default_factory=FakeProcesses)

    def engine(self) -> Engine:
        self.speech_out._mic = self.audio_in  # noqa: SLF001 - the fakes watch each other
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
            processes=self.processes,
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

    def post(
        self,
        agent_id: str,
        text: str,
        kind: str = "message",
        question_id: str | None = None,
    ) -> None:
        """Put a message in an agent's Inbox, as the routing code will."""
        self.daemon.submit(
            self.daemon.post(agent_id, kind, text, question_id=question_id)  # type: ignore[arg-type]  # tests pass a plain str kind
        ).result(timeout=10)


def run(cli: CliRunner, *args: str) -> tuple[int, dict[str, Any]]:
    """Run `vox <args> --json`; the exit code and the reply, success or error."""
    result = cli.invoke(app, [*args, "--json"])
    return result.exit_code, json.loads(result.output)


def ok(cli: CliRunner, *args: str) -> dict[str, Any]:
    """Run `vox <args> --json`, which must succeed; the reply."""
    code, reply = run(cli, *args)
    assert code == 0, reply
    return reply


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


@dataclass
class OpenCodeRequest:
    """One request the fake OpenCode server received."""

    path: str
    body: dict[str, object]
    authorization: str | None


class FakeOpenCodeServer:
    """A local HTTP server speaking OpenCode v2's session route, recording what arrives.

    `status` is what it answers; use it as a context manager and read `.url`.
    """

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requests: list[OpenCodeRequest] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers.get("Content-Length", 0))
                outer.requests.append(
                    OpenCodeRequest(
                        self.path,
                        json.loads(self.rfile.read(size)),
                        self.headers.get("Authorization"),
                    )
                )
                self.send_response(outer.status)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                """Keep the test output quiet."""

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> "FakeOpenCodeServer":
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
