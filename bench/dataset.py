"""`just bench-data`: a larger, opt-in clip set from LibriSpeech test-clean.

LibriSpeech (Panayotov, Chen, Povey, Khudanpur; ICASSP 2015) is read English speech from
LibriVox audiobooks, released on OpenSLR (https://www.openslr.org/12/) under CC BY 4.0.
The licence allows this use with attribution, which `docs/release-checklist.md` and the PR give. The
audio is downloaded on demand into a gitignored cache and never committed.

test-clean has 2620 utterances of 1.3 to 35 s, and only 92 of them over 20 s, too few
for the 20 to 40 s band. So the long bands are filled by joining consecutive utterances
of one chapter, with a short silence between and their texts joined in reading order.

The sample is a fixed, seeded pick, a few utterances per five-second band, written as a
clip set (`manifest.json` and 16 kHz mono WAV files) that `just bench clips=<cache>` runs.
It is a second view next to Jeff's clips, never the release gate.
"""

import hashlib
import io
import json
import random
import shutil
import tarfile
import urllib.request
import wave
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import soundfile
import typer

from bench import LONG_LIMIT_SECONDS, SHORT_LIMIT_SECONDS

ARCHIVE_URL = "https://www.openslr.org/resources/12/test-clean.tar.gz"
ARCHIVE_NAME = "test-clean.tar.gz"
ARCHIVE_SHA256 = "39fde525e59672dc6d1551919b1478f724438a95aa55f874b576be21967e6c23"
"""Of the archive OpenSLR serves (its published MD5 is 32fa31d27d2e1cad72775fee3f4849a9)."""

DEFAULT_CACHE = Path(".bench-cache") / "librispeech"
SEED = 146
PER_BAND = 40
"""Utterances picked per band; 8 bands is 320 clips."""

BAND_SECONDS = 5
GAP_SECONDS = 0.3
"""Silence put between two joined utterances."""

RATE = 16_000

app = typer.Typer(add_completion=False, help="Build the LibriSpeech bench clip set.")


class DatasetError(Exception):
    """The dataset could not be fetched or built; the message is one line for people."""


@dataclass(frozen=True)
class Utterance:
    """One LibriSpeech utterance: its id (`speaker-chapter-number`), text and length."""

    name: str
    text: str
    seconds: float

    @property
    def chapter(self) -> tuple[str, str]:
        """The speaker and chapter it belongs to."""
        speaker, chapter, _ = self.name.split("-")
        return speaker, chapter

    @property
    def number(self) -> int:
        """Its place in its chapter."""
        return int(self.name.rsplit("-", 1)[1])


def download(url: str, dest: Path) -> None:
    """Stream `url` to `dest`."""
    with (
        urllib.request.urlopen(url, timeout=60) as reply,
        dest.open("wb") as out,
    ):  # a fixed https URL
        shutil.copyfileobj(reply, out)


def sha256_of(path: Path) -> str:
    """The SHA-256 of a file, read in pieces."""
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while piece := file.read(1 << 20):
            digest.update(piece)
    return digest.hexdigest()


def require_archive(
    cache: Path, sha256: str, fetch: Callable[[str, Path], None]
) -> Path:
    """The verified archive in `cache`, downloaded when it is missing or does not match.

    Raises DatasetError when what was downloaded does not match `sha256`; that file is
    deleted, so a bad download is never used.
    """
    archive = cache / ARCHIVE_NAME
    if archive.exists() and sha256_of(archive) == sha256:
        return archive
    archive.unlink(missing_ok=True)
    fetch(ARCHIVE_URL, archive)
    if (got := sha256_of(archive)) != sha256:
        archive.unlink()
        raise DatasetError(f"{ARCHIVE_NAME} has sha256 {got}, expected {sha256}")
    return archive


def scan(archive: Path) -> list[Utterance]:
    """Every utterance in the archive with its text and length, read without extracting."""
    texts: dict[str, str] = {}
    seconds: dict[str, float] = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = Path(member.name).name
            file = tar.extractfile(member)
            assert file  # a regular file
            if name.endswith(".trans.txt"):
                for line in file.read().decode().splitlines():
                    utterance, _, text = line.partition(" ")
                    texts[utterance] = text
            elif name.endswith(".flac"):
                seconds[name.removesuffix(".flac")] = soundfile.info(file).duration
    return [Utterance(n, texts[n], seconds[n]) for n in sorted(seconds) if n in texts]


def pick(
    utterances: list[Utterance], seed: int, per_band: int
) -> list[list[Utterance]]:
    """The seeded sample, each clip a run of consecutive utterances of one chapter.

    Runs are one utterance up to 20 s. Past that a run grows, from each possible first
    utterance, until it reaches the band's lower edge, and counts when it is still under
    the upper one. No utterance is used twice. A band the corpus cannot fill stays short.
    """
    rng = random.Random(seed)  # a sample, not a secret
    chapters: dict[tuple[str, str], list[Utterance]] = defaultdict(list)
    for utterance in sorted(utterances, key=lambda u: (u.chapter, u.number)):
        chapters[utterance.chapter].append(utterance)
    used: set[str] = set()
    picked: list[list[Utterance]] = []
    edges = range(0, int(LONG_LIMIT_SECONDS), BAND_SECONDS)
    for low in reversed(edges):  # the scarce long bands choose first
        high = low + BAND_SECONDS
        joining = low >= SHORT_LIMIT_SECONDS
        candidates = []
        for chapter in chapters.values():
            for start in range(len(chapter)):
                run = [chapter[start]]
                total = run[0].seconds
                while joining and total < low and start + len(run) < len(chapter):
                    run.append(chapter[start + len(run)])
                    total += run[-1].seconds + GAP_SECONDS
                if low <= total < high:
                    candidates.append(run)
        rng.shuffle(candidates)
        chosen = 0
        for run in candidates:
            if chosen == per_band:
                break
            if any(u.name in used for u in run):
                continue
            used.update(u.name for u in run)
            picked.append(run)
            chosen += 1
    return sorted(picked, key=lambda run: (sum(u.seconds for u in run), run[0].name))


def clip_name(run: list[Utterance]) -> str:
    """`speaker-chapter-number.wav`, with `+n` for a run of n utterances."""
    joined = f"+{len(run)}" if len(run) > 1 else ""
    return f"{run[0].name}{joined}.wav"


def write_clip(path: Path, pieces: list[bytes]) -> None:
    """Write 16 kHz mono 16-bit PCM `pieces`, with a gap between, as a WAV file."""
    gap = b"\x00\x00" * int(GAP_SECONDS * RATE)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(gap.join(pieces))


def decode(flac: bytes, name: str) -> bytes:
    """16-bit PCM of a FLAC file, which must be 16 kHz mono."""
    audio, rate = soundfile.read(io.BytesIO(flac), dtype="int16")
    if rate != RATE or audio.ndim != 1:
        raise DatasetError(f"{name} is not 16 kHz mono")
    return bytes(audio.tobytes())


def prepare(
    cache: Path,
    *,
    seed: int = SEED,
    per_band: int | None = None,
    sha256: str | None = None,
    fetch: Callable[[str, Path], None] | None = None,
) -> int:
    """Fetch and verify the archive, then write the seeded sample into `cache`.

    Returns the number of clips. The sample replaces any earlier one in `cache`.
    """
    cache.mkdir(parents=True, exist_ok=True)
    archive = require_archive(cache, sha256 or ARCHIVE_SHA256, fetch or download)
    runs = pick(scan(archive), seed, PER_BAND if per_band is None else per_band)
    wanted = {u.name for run in runs for u in run}
    audio: dict[str, bytes] = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            name = Path(member.name).name.removesuffix(".flac")
            if member.isfile() and member.name.endswith(".flac") and name in wanted:
                file = tar.extractfile(member)
                assert file  # a regular file
                audio[name] = decode(file.read(), name)
    for old in cache.glob("*.wav"):
        old.unlink()
    manifest = {}
    for run in runs:
        name = clip_name(run)
        write_clip(cache / name, [audio[u.name] for u in run])
        manifest[name] = " ".join(u.text for u in run)
    (cache / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return len(manifest)


@app.command()
def build(
    cache: Annotated[
        Path, typer.Option(help="Where the clip set goes.")
    ] = DEFAULT_CACHE,
) -> None:
    """Download LibriSpeech test-clean, check it and write the sample as a clip set."""
    typer.echo(f"LibriSpeech test-clean, CC BY 4.0, {ARCHIVE_URL}")
    try:
        count = prepare(cache)
    except DatasetError as refusal:
        typer.echo(str(refusal))
        raise typer.Exit(1) from None
    typer.echo(
        f"{count} clips in {cache}; run: just bench clips={cache} out=bench-data-result.json"
    )


if __name__ == "__main__":
    app()
