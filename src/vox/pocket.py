"""Speech output through Pocket TTS's Rust program, played through the speakers.

The program runs as a local HTTP server on a private port, started with the Daemon so
the first reply is quick. A reply is one streamed request: 16-bit mono PCM at 24 kHz
after a 44-byte WAV header; hanging up early stops the generation. Needs the real
program and speakers, so it is tested on the Mac by hand, never in `just check`.
"""

import contextlib
import http.client
import logging
import socket
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from vox.engine import SpeechError
from vox.speech_program import locate_program
from vox.voices import DEFAULT_VOICE

logger = logging.getLogger("vox.pocket")

RATE = 24_000
WAV_HEADER_BYTES = 44
HTTP_OK = 200
START_SECONDS = 120.0
"""How long the first start may take: the model downloads (about 220 MB) once."""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class PocketSpeechOut:
    """Speaks through the Pocket TTS program; one reply plays at a time."""

    def __init__(self, directory: Path, language: str = "english") -> None:
        """Keep the program and what it needs in `directory`."""
        self._directory = directory
        self._language = language
        self._process: subprocess.Popen[bytes] | None = None
        self._port = 0
        self._started = threading.Lock()
        self._cut = threading.Event()
        self._stream: Any = None

    def prepare(self, voice: str) -> None:
        """Start the program, then have it fetch `voice` if it is not yet to hand."""
        self._ensure_running()
        self._request("/tts", {"text": ".", "voice_url": voice}, play=False)

    def speak(self, text: str, voice: str) -> None:
        """Speak `text` in `voice` until it ends or `stop` cuts it."""
        self._ensure_running()
        self._cut.clear()
        self._request("/tts", {"text": text, "voice_url": voice}, play=True)

    def stop(self) -> None:
        """Cut the reply off at once, without waiting for the chunk being played."""
        self._cut.set()
        stream = self._stream
        if stream is not None:
            with contextlib.suppress(Exception):  # it may be closing on its own
                stream.abort()  # drops what is buffered: silence now, not in ~85 ms

    def close(self) -> None:
        """Stop the program."""
        self._cut.set()
        if self._process and self._process.poll() is None:
            self._process.terminate()
        self._process = None

    def _ensure_running(self) -> None:
        with self._started:
            if self._process and self._process.poll() is None:
                return
            program = locate_program(self._directory)
            self._port = _free_port()
            self._process = subprocess.Popen(
                [
                    str(program),
                    "serve",
                    "--port",
                    str(self._port),
                    "--language",
                    self._language,
                    "--default-voice",
                    DEFAULT_VOICE,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + START_SECONDS
            while time.monotonic() < deadline:
                if self._process.poll() is not None:
                    raise SpeechError("The speech program stopped as it started.")
                try:
                    connection = http.client.HTTPConnection(
                        "127.0.0.1", self._port, timeout=2
                    )
                    connection.request("GET", "/health")
                    if connection.getresponse().status == HTTP_OK:
                        return
                except OSError:
                    time.sleep(0.2)
            raise SpeechError("The speech program did not become ready.")

    def _request(self, path: str, form: dict[str, str], *, play: bool) -> None:
        import sounddevice  # noqa: PLC0415 - PortAudio loads only when something is spoken

        connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=60)
        stream = (
            sounddevice.RawOutputStream(
                samplerate=RATE, channels=1, dtype="int16", latency="low"
            )
            if play
            else None
        )
        try:
            connection.request(
                "POST",
                path,
                urllib.parse.urlencode(form),
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
            response = connection.getresponse()
            if response.status != HTTP_OK:
                raise SpeechError(
                    f"The speech program refused: {response.read()[:200]!r}"
                )
            response.read(WAV_HEADER_BYTES)
            self._stream = stream
            if stream:
                stream.start()
            odd = b""
            while (data := response.read1(4096)) and not self._cut.is_set():
                data = odd + data
                odd = data[len(data) & ~1 :]
                if stream:
                    stream.write(data[: len(data) & ~1])
        except (OSError, sounddevice.PortAudioError) as error:
            if not self._cut.is_set():  # a cut aborts the stream under the write
                raise SpeechError(f"The speech program failed: {error}") from error
        finally:
            self._stream = None
            connection.close()  # hanging up early stops the generation
            if stream:
                if self._cut.is_set():
                    stream.abort()
                else:
                    stream.stop()
                stream.close()
