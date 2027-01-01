"""Run the bench: `python -m bench [run|compare|bars]`; see `just bench`."""

import asyncio
import json
import os
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer

from bench import (
    Clip,
    compare,
    load_clips,
    default_result,
    misses,
    summarise,
    word_error_rate,
    word_errors,
)
from vox.connection import Endpoint, vox_home
from vox.daemon import Daemon
from vox.engine import (
    NOTICE_SECONDS,
    Cue,
    Engine,
    KeyEvent,
    NoDisplay,
    SpeechToText,
    SystemClock,
    VoiceDetector,
)
from vox.models import ensure_speech_model, ensure_voice_model
from vox.settings import SettingsStore
from vox.speaker import Utterance
from vox.speech import SherpaSpeechToText, SherpaVoiceDetector

app = typer.Typer(add_completion=False, help="Dictation latency, key release to paste.")
CHUNK_BYTES = 16_000 * 2  # one second of audio, as the mic hands it over
SETTLE_SECONDS = 0.3
DEFAULT_SPEED = 10.0
DEFAULT_CLIPS = Path(__file__).parent / "clips"


class ClipAudio:
    """A mic that "hears" the clip it was loaded with."""

    def __init__(self, speed: float = 0.0) -> None:
        """With `speed` > 0 the clip arrives as it is "spoken", `speed` times real time."""
        self.clip = b""
        self.speed = speed
        self.recording = threading.Event()
        self.delivered = threading.Event()
        """Set once all of the clip has been handed over (at once, or by the feeder)."""
        self._chunks: list[bytes] = []
        self._lock = threading.Lock()
        self._halt = threading.Event()

    def load(self, clip: Clip) -> None:
        self.clip = clip.audio

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def start(self) -> None:
        pieces = [
            self.clip[i : i + CHUNK_BYTES]
            for i in range(0, len(self.clip), CHUNK_BYTES)
        ]
        with self._lock:
            self._chunks = [] if self.speed else pieces
        self.delivered.clear()
        self.recording.set()
        self._halt = halt = threading.Event()
        if not self.speed:
            self.delivered.set()
        else:
            threading.Thread(
                target=self._speak, args=(pieces, halt), daemon=True
            ).start()

    def _speak(self, pieces: list[bytes], halt: threading.Event) -> None:
        """Hand the mic's audio over a second of clip at a time, at `speed`."""
        for piece in pieces:
            time.sleep(len(piece) / CHUNK_BYTES / self.speed)
            with self._lock:
                if halt.is_set():
                    return
                self._chunks.append(piece)
        self.delivered.set()

    def stop(self) -> None:
        self.recording.clear()
        self._halt.set()  # a Dictation cut short stops being spoken

    def read(self) -> bytes:
        with self._lock:
            if self.speed:
                chunks, self._chunks = self._chunks, []
                return b"".join(chunks)
            return (
                self._chunks.pop(0)
                if self._chunks and not self.recording.is_set()
                else b""
            )

    def hearing(self) -> bool:
        return True  # a replayed clip is real audio from the first frame

    def delivery_delay(self) -> float:
        return 0.0  # the bench times a mic with no Bluetooth wait

    def recover(self) -> None:
        pass


class TimedPaste:
    """Paste that records when, and what, instead of typing."""

    def __init__(self) -> None:
        self.at = 0.0
        self.text = ""
        self.done = threading.Event()

    def paste(self, text: str, *, enter: bool = False) -> None:  # noqa: ARG002
        self.at = time.perf_counter()
        self.text = text
        self.done.set()


class TimedSpeechOut:
    """A Voice reply that "plays" until cut, noting the moment of the cut."""

    def __init__(self) -> None:
        self.playing = threading.Event()
        self.cut_at = 0.0
        self.cut = threading.Event()

    def prepare(self, voice: str) -> None:
        pass

    def speak(self, text: str, voice: str) -> None:  # noqa: ARG002
        self.cut.clear()
        self.playing.set()
        self.cut.wait(timeout=30)
        self.playing.clear()

    def stop(self) -> None:
        if self.playing.is_set():
            self.cut_at = time.perf_counter()
            self.cut.set()

    def close(self) -> None:
        pass


class Keyboard:
    """A keyboard the bench types on."""

    def __init__(self) -> None:
        self.on_key: KeyEvent | None = None

    def listen(self, on_key: KeyEvent) -> None:
        self.on_key = on_key

    def stop(self) -> None:
        self.on_key = None

    def press(self, key: str, down: bool) -> None:
        assert self.on_key
        self.on_key(key, down)


class Silent(NoDisplay):
    """No screen, and no log line per notice."""

    def notice(self, text: str, seconds: float = NOTICE_SECONDS) -> None:
        pass

    def play(self, cue: Cue) -> None:
        pass


class Rig:
    """A Daemon on the real models, driven by a simulated key, timed to the paste."""

    def __init__(
        self,
        voice_detector: VoiceDetector,
        speech_to_text: SpeechToText,
        scratch: Path,
        speed: float = 0.0,
    ) -> None:
        self.audio = ClipAudio(speed)
        self.paste = TimedPaste()
        self.keys = Keyboard()
        self.speech = TimedSpeechOut()
        self.startup_ms = 0.0
        engine = Engine(
            clock=SystemClock(),
            audio_in=self.audio,
            voice_detector=voice_detector,
            speech_to_text=speech_to_text,
            speech_out=self.speech,
            paste=self.paste,
            hotkeys=self.keys,
            display=Silent(),
        )
        self.daemon = Daemon(
            engine,
            Endpoint.for_home(scratch),
            SettingsStore(scratch / "settings.toml"),
            log_directory=scratch / "logs",
        )
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        asyncio.run(self.daemon.serve(on_ready=self._ready.set))

    def start(self) -> None:
        began = time.perf_counter()
        self._thread.start()
        if not self._ready.wait(timeout=120):
            raise TimeoutError("the Daemon did not start")
        self.startup_ms = (time.perf_counter() - began) * 1000

    def stop(self) -> None:
        self.daemon.stop()
        self._thread.join(timeout=10)

    def dictate(self, clip: Clip) -> tuple[float, str]:
        """Milliseconds from releasing the key to the paste call, and the text."""
        self.audio.load(clip)
        self.paste.done.clear()
        self.keys.press("right_command", True)
        if not self.audio.recording.wait(timeout=5):
            raise TimeoutError("the Dictation did not start")
        if not self.audio.delivered.wait(
            timeout=120
        ):  # the key is held while it is said
            raise TimeoutError("the clip was not all spoken")
        released = time.perf_counter()
        self.keys.press("right_command", False)
        if not self.paste.done.wait(timeout=60):
            raise TimeoutError("nothing was pasted")
        return (self.paste.at - released) * 1000, self.paste.text

    def barge_in(self) -> float:
        """Milliseconds from a dictation key going down to a playing reply being cut."""
        self.speech.cut.clear()
        self.daemon.submit(self._speak())
        if not self.speech.playing.wait(timeout=5):
            raise TimeoutError("the reply did not start")
        pressed = time.perf_counter()
        self.keys.press("right_command", True)
        if not self.speech.cut.wait(timeout=5):
            raise TimeoutError("the reply was not cut")
        self.keys.press("right_command", False)
        while self.daemon.dictation_id:  # let the Dictation end before the next try
            time.sleep(0.005)
        time.sleep(
            SETTLE_SECONDS
        )  # keys are acted on in order: finish this release first
        return (self.speech.cut_at - pressed) * 1000

    async def _speak(self) -> None:
        self.daemon.speaker.enqueue(Utterance("bench", "bench", "a long reply"))


def measure(
    rig: Rig, clips: list[Clip], repeats: int, say: Callable[[str], None]
) -> dict[str, Any]:
    """Replay every clip `repeats` times (after one warm-up) and summarise."""
    rig.dictate(min(clips, key=lambda c: c.seconds))  # warm-up, not counted
    barge_in = summarise({"barge_in": [rig.barge_in() for _ in range(repeats * 4)]})[
        "barge_in"
    ]
    samples: dict[str, list[float]] = {}
    wrong: dict[str, list[int]] = {}  # per bucket: words wrong, words expected
    detail = {}
    for clip in clips:
        times = []
        text = ""
        for _ in range(repeats):
            ms, text = rig.dictate(clip)
            times.append(ms)
        samples.setdefault(clip.bucket, []).extend(times)
        errors, words = word_errors(clip.text, text)
        total = wrong.setdefault(clip.bucket, [0, 0])
        total[0] += errors
        total[1] += words
        detail[clip.name] = {
            "seconds": round(clip.seconds, 1),
            "median_ms": round(sorted(times)[len(times) // 2], 1),
            "word_error_rate": round(word_error_rate(clip.text, text), 3),
        }
        say(f"  {clip.name}: {detail[clip.name]}")
    return {
        "startup_ms": round(rig.startup_ms, 1),
        "buckets": summarise(samples),
        "word_error_rate": {
            bucket: round(errors / max(words, 1), 3)
            for bucket, (errors, words) in wrong.items()
        },
        "clips": detail,
        "barge_in": barge_in,
    }


@app.command()
def run(
    clips: Annotated[Path, typer.Option(help="A clip set folder.")] = DEFAULT_CLIPS,
    repeats: Annotated[int, typer.Option(help="Replays of each clip.")] = 8,
    threads: Annotated[
        int | None,
        typer.Option(help="CPU threads for speech-to-text (default: vox's own)."),
    ] = None,
    speed: Annotated[
        float,
        typer.Option(
            help="Speak each clip this many times faster than real time while the "
            "key is held (0 hands it over at once); a faster hold leaves less time "
            "to work before release, so it is the harder test."
        ),
    ] = DEFAULT_SPEED,
    out: Annotated[
        Path | None,
        typer.Option(
            help="Write the result as JSON; default bench-result.json, or the file "
            "a downloaded set names for itself, so it never replaces that one."
        ),
    ] = None,
) -> None:
    """Replay the clips through a Daemon on the real models and report latency."""
    models = vox_home() / "models"
    ensure_voice_model(models)  # downloads are not startup time
    ensure_speech_model(models)
    with tempfile.TemporaryDirectory(prefix="vb") as scratch:
        os.environ["VOX_CONFIG_HOME"] = str(Path(scratch) / "config")
        rig = Rig(
            SherpaVoiceDetector(models),
            SherpaSpeechToText(models, **({"num_threads": threads} if threads else {})),
            Path(scratch),
            speed,
        )
        rig.start()
        try:
            result = measure(rig, load_clips(clips), repeats, typer.echo)
        finally:
            rig.stop()
    typer.echo(f"startup {result['startup_ms']:g} ms")
    for bucket, got in result["buckets"].items():
        error = result["word_error_rate"].get(bucket)
        typer.echo(
            f"{bucket}: p50 {got['p50']:g} ms  p90 {got['p90']:g} ms  (n={got['n']})"
            + (f"  WER {error:.1%}" if error is not None else "")
        )
    got = result["barge_in"]
    typer.echo(
        f"barge-in: p50 {got['p50']:g} ms  p90 {got['p90']:g} ms  (n={got['n']})"
    )
    out = out or default_result(clips)
    out.write_text(json.dumps(result, indent=2))
    typer.echo(f"result written to {out}")


@app.command("compare")
def compare_command(
    base: Path,
    head: Path,
    max_slower: Annotated[
        float, typer.Option(help="Allowed slowdown, 0.25 = 25%.")
    ] = 0.25,
) -> None:
    """Fail when `head`'s p50 is more than `max_slower` over `base`'s."""
    problems = compare(
        json.loads(base.read_text()), json.loads(head.read_text()), max_slower
    )
    for problem in problems:
        typer.echo(problem)
    if problems:
        raise typer.Exit(1)
    typer.echo("no bucket is slower than the allowance")


@app.command()
def bars(result: Path) -> None:
    """Fail when `result` misses the spec's absolute bars (the release gate)."""
    problems = misses(json.loads(result.read_text()))
    for problem in problems:
        typer.echo(problem)
    if problems:
        raise typer.Exit(1)
    typer.echo("every bar is met")


if __name__ == "__main__":
    app()
