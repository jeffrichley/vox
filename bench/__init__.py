"""`just bench`: how long a Dictation takes from key release to paste.

The measuring is plain functions, tested without models; `bench.__main__` replays
clips through a real Daemon with the real models. A clip set is a folder of 16 kHz
mono 16-bit WAV files and a `manifest.json` mapping each file name to the words
spoken in it. `bench/clips` is the synthetic set committed for contributors; point
`--clips` at another folder (Jeff's recorded set) and nothing else changes.
"""

import json
import re
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SHORT_LIMIT_SECONDS = 20.0
"""Clips up to this long are the short bucket; longer ones are the long bucket."""

LONG_LIMIT_SECONDS = 40.0
"""Clips longer than this are not part of the spec's two buckets and are not timed."""

SHORT = "up_to_20s"
LONG = "20_to_40s"

BARS: dict[str, dict[str, float]] = {
    SHORT: {"p50": 150.0, "p90": 250.0},
    LONG: {"p90": 600.0},
}
"""The spec's absolute bars in milliseconds, for the M5 Max at release."""

BARGE_IN_BAR_MS = 50.0
"""Barge-in, a dictation key going down to the Voice reply being cut: p90 at most this."""


@dataclass(frozen=True)
class Clip:
    """One recorded clip: its audio (16 kHz mono int16) and the words spoken."""

    name: str
    audio: bytes
    text: str

    @property
    def seconds(self) -> float:
        """How long the clip is."""
        return len(self.audio) / 2 / 16_000

    @property
    def bucket(self) -> str:
        """Which latency bucket it belongs to."""
        return SHORT if self.seconds <= SHORT_LIMIT_SECONDS else LONG


def load_clips(folder: Path) -> list[Clip]:
    """The clips of the set in `folder`, in manifest order.

    Raises ValueError for a clip that is not 16 kHz mono 16-bit, or one longer than
    the long bucket allows, so a bad set fails before anything is timed.
    """
    manifest: dict[str, str] = json.loads((folder / "manifest.json").read_text())
    clips = []
    for file, text in manifest.items():
        with wave.open(str(folder / file)) as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (
                16_000,
                1,
                2,
            ):
                raise ValueError(f"{file} is not 16 kHz mono 16-bit")
            clip = Clip(file, wav.readframes(wav.getnframes()), text)
        if clip.seconds > LONG_LIMIT_SECONDS:
            raise ValueError(f"{file} is longer than {LONG_LIMIT_SECONDS:g} s")
        clips.append(clip)
    return clips


RESULT_FILE = "bench-result.json"
"""What `just bench-bars` reads, and where a run of any clip set lands by default."""

RESULT_NAME_FILE = "result-file"
"""A downloaded set writes here the result file its runs default to."""


def default_result(folder: Path) -> Path:
    """Where a run of the set in `folder` writes its result when `--out` is not given.

    A set from `just bench-data` and its siblings names its own file, so running one
    never replaces the `bench-result.json` that `just bench-bars` reads.
    """
    named = folder / RESULT_NAME_FILE
    return Path(named.read_text().strip() if named.exists() else RESULT_FILE)


def percentile(values: list[float], fraction: float) -> float:
    """The `fraction` (0 to 1) percentile of `values`, interpolating between ranks."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def word_errors(expected: str, heard: str) -> tuple[int, int]:
    """Words wrong in `heard` against `expected` (edit distance), and words expected."""
    words = [re.findall(r"[a-z0-9']+", s.lower()) for s in (expected, heard)]
    want, got = words
    row = list(range(len(got) + 1))
    for i, w in enumerate(want, 1):
        prev, row[0] = row[0], i
        for j, g in enumerate(got, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (w != g))
    return row[-1], len(want)


def word_error_rate(expected: str, heard: str) -> float:
    """Words wrong in `heard` against `expected`, as a fraction (edit distance)."""
    errors, total = word_errors(expected, heard)
    return errors / max(total, 1)


def summarise(samples: dict[str, list[float]]) -> dict[str, Any]:
    """Per-bucket count, p50 and p90 (ms) from `samples`, bucket name to latencies."""
    return {
        bucket: {
            "n": len(ms),
            "p50": round(percentile(ms, 0.5), 1),
            "p90": round(percentile(ms, 0.9), 1),
        }
        for bucket, ms in samples.items()
        if ms
    }


def compare(base: dict[str, Any], head: dict[str, Any], max_slower: float) -> list[str]:
    """The buckets whose p50 in `head` is more than `max_slower` (0.25 = 25%) over `base`."""
    problems = []
    for bucket, now in head["buckets"].items():
        before = base["buckets"].get(bucket)
        if before and now["p50"] > before["p50"] * (1 + max_slower):
            problems.append(
                f"{bucket}: p50 {before['p50']:g} ms -> {now['p50']:g} ms "
                f"(more than {max_slower:.0%} slower)"
            )
    return problems


def misses(result: dict[str, Any]) -> list[str]:
    """The spec's absolute bars (`BARS`, `BARGE_IN_BAR_MS`) that `result` misses."""
    problems = []
    for bucket, bars in BARS.items():
        got = result["buckets"].get(bucket)
        if got is None:
            problems.append(f"{bucket}: no clips measured")
            continue
        problems.extend(
            f"{bucket}: {stat} {got[stat]:g} ms over the {limit:g} ms bar"
            for stat, limit in bars.items()
            if got[stat] > limit
        )
    barge_in = result.get("barge_in")
    if barge_in is None:
        problems.append("barge_in: not measured")
    elif barge_in["p90"] > BARGE_IN_BAR_MS:
        problems.append(
            f"barge_in: p90 {barge_in['p90']:g} ms over the {BARGE_IN_BAR_MS:g} ms bar"
        )
    return problems
