"""`just bench-data` and its siblings: larger, opt-in clip sets from LibriSpeech.

LibriSpeech (Panayotov, Chen, Povey, Khudanpur; ICASSP 2015) is read English speech from
LibriVox audiobooks, released on OpenSLR (https://www.openslr.org/12/) under CC BY 4.0.
The licence allows this use with attribution, which `docs/release-checklist.md` and the
PR give. The audio is downloaded on demand into a gitignored cache and never committed.
Three sets are built, each from one of two archives:

- `librispeech`: test-clean, clean read speech, the silences between utterances kept.
- `unbroken`: the same utterances with their silences trimmed and joined, 10 to 40 s,
  so no pause of half a second gives the Dictation a place to cut; release-time latency
  on speech that is transcribed almost wholly after the key comes up.
- `other`: test-other, the corpus's harder half: speakers with stronger accents, noisier
  or poorer recordings.

test-clean has 2620 utterances of 1.3 to 35 s, and only 92 of them over 20 s, too few
for the 20 to 40 s band. So the long bands are filled by joining consecutive utterances
of one chapter, with a short silence between and their texts joined in reading order.

The sample is a fixed, seeded pick, a few utterances per five-second band, written as a
clip set (`manifest.json` and 16 kHz mono WAV files) that `just bench <cache>` runs.
A set also names the result file its runs default to, so none replaces the
`bench-result.json` that `just bench-bars` reads. They are second views next to Jeff's
clips, never the release gate.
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

import numpy as np
import soundfile
import typer
from numpy.typing import NDArray

from bench import LONG_LIMIT_SECONDS, RESULT_NAME_FILE, SHORT_LIMIT_SECONDS

SEED = 146
BAND_SECONDS = 5
RATE = 16_000

FRAME = RATE // 50
"""Samples in the 20 ms frames silence is judged in."""
PAD_FRAMES = 2
"""Frames of quiet kept around speech, so a word's edge is not clipped."""
MAX_PAUSE_FRAMES = 10
"""The longest silence left inside an utterance, 0.2 s: under the 0.5 s that cuts one."""


@dataclass(frozen=True)
class Corpus:
    """One clip set: which archive it is built from and how its clips are cut."""

    name: str
    """The set's name: its cache folder, and `bench-<name>-result.json` its result."""
    title: str
    archive_name: str
    sha256: str
    """Of the archive OpenSLR serves (its published MD5 is in `md5sum.txt` there)."""
    per_band: int
    """Utterances picked per band."""
    first_band: int = 0
    """Lower edge, in seconds, of the shortest band."""
    join_from: float = SHORT_LIMIT_SECONDS
    """Bands from this length up are filled by joining consecutive utterances."""
    gap_seconds: float = 0.3
    """Silence put between two joined utterances."""
    unbroken: bool = False
    """Trim every utterance's silences before joining, so the clips have no pause."""

    @property
    def url(self) -> str:
        """Where OpenSLR serves the archive."""
        return f"https://www.openslr.org/resources/12/{self.archive_name}"

    @property
    def result_file(self) -> str:
        """The result file a run of this set defaults to."""
        return f"bench-{self.name}-result.json"


LIBRISPEECH = Corpus(
    "librispeech",
    "LibriSpeech test-clean",
    "test-clean.tar.gz",
    "39fde525e59672dc6d1551919b1478f724438a95aa55f874b576be21967e6c23",
    per_band=40,
)
UNBROKEN = Corpus(
    "unbroken",
    "LibriSpeech test-clean, silences trimmed",
    LIBRISPEECH.archive_name,
    LIBRISPEECH.sha256,
    per_band=20,
    first_band=10,
    join_from=10,
    gap_seconds=0.1,
    unbroken=True,
)
OTHER = Corpus(
    "other",
    "LibriSpeech test-other",
    "test-other.tar.gz",
    "d09c181bba5cf717b3dee7d4d592af11a3ee3a09e08ae025c5506f6ebe961c29",
    per_band=40,
)
CORPORA = {corpus.name: corpus for corpus in (LIBRISPEECH, UNBROKEN, OTHER)}

app = typer.Typer(add_completion=False, help="Build a LibriSpeech bench clip set.")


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
    cache: Path, corpus: Corpus, fetch: Callable[[str, Path], None]
) -> Path:
    """The verified archive in `cache`, downloaded when it is missing or does not match.

    Raises DatasetError when what was downloaded does not match the corpus's sha256;
    that file is deleted, so a bad download is never used.
    """
    archive = cache / corpus.archive_name
    if archive.exists() and sha256_of(archive) == corpus.sha256:
        return archive
    archive.unlink(missing_ok=True)
    fetch(corpus.url, archive)
    if (got := sha256_of(archive)) != corpus.sha256:
        archive.unlink()
        raise DatasetError(
            f"{corpus.archive_name} has sha256 {got}, expected {corpus.sha256}"
        )
    return archive


def trim(audio: NDArray[np.int16]) -> NDArray[np.int16]:
    """`audio` without its silent ends, and no silence inside longer than 0.2 s.

    A frame is silent when it is well under the utterance's loud frames, so the noise
    floor of a recording does not count as speech. Speech keeps a little quiet around it.
    """
    frames = np.pad(audio, (0, -len(audio) % FRAME)).reshape(-1, FRAME)
    level = np.sqrt((frames.astype(np.float64) ** 2).mean(axis=1))
    voiced = level >= max(30.0, 0.05 * float(np.percentile(level, 95)))
    if not voiced.any():
        return audio[:0]
    first, last = np.flatnonzero(voiced)[[0, -1]]
    keep = np.ones(len(frames), dtype=bool)
    keep[: max(first - PAD_FRAMES, 0)] = False
    keep[last + PAD_FRAMES + 1 :] = False
    run = 0
    for index in range(len(frames)):
        run = 0 if voiced[index] else run + 1
        if run > MAX_PAUSE_FRAMES:
            keep[index] = False
    return np.ascontiguousarray(frames[keep].reshape(-1))


def scan(archive: Path, *, unbroken: bool = False) -> list[Utterance]:
    """Every utterance in the archive with its text and length, read without extracting.

    With `unbroken` the length is what is left once the utterance's silences are trimmed.
    """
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
                key = name.removesuffix(".flac")
                seconds[key] = (
                    len(trim(read_audio(file.read(), key))) / RATE
                    if unbroken
                    else soundfile.info(file).duration
                )
    return [Utterance(n, texts[n], seconds[n]) for n in sorted(seconds) if n in texts]


def pick(
    utterances: list[Utterance],
    seed: int,
    per_band: int,
    corpus: Corpus = LIBRISPEECH,
) -> list[list[Utterance]]:
    """The seeded sample, each clip a run of consecutive utterances of one chapter.

    Below the corpus's `join_from` a run is one utterance. From there a run grows, from
    each possible first utterance, until it reaches the band's lower edge, and counts
    when it is still under the upper one. No utterance is used twice. A band the corpus
    cannot fill stays short.
    """
    rng = random.Random(seed)  # a sample, not a secret
    chapters: dict[tuple[str, str], list[Utterance]] = defaultdict(list)
    for utterance in sorted(utterances, key=lambda u: (u.chapter, u.number)):
        chapters[utterance.chapter].append(utterance)
    used: set[str] = set()
    picked: list[list[Utterance]] = []
    edges = range(corpus.first_band, int(LONG_LIMIT_SECONDS), BAND_SECONDS)
    for low in reversed(edges):  # the scarce long bands choose first
        high = low + BAND_SECONDS
        joining = low >= corpus.join_from
        candidates = []
        for chapter in chapters.values():
            for start in range(len(chapter)):
                run = [chapter[start]]
                total = run[0].seconds
                while joining and total < low and start + len(run) < len(chapter):
                    run.append(chapter[start + len(run)])
                    total += run[-1].seconds + corpus.gap_seconds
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


def write_clip(path: Path, pieces: list[bytes], gap_seconds: float) -> None:
    """Write 16 kHz mono 16-bit PCM `pieces`, with a gap between, as a WAV file."""
    gap = b"\x00\x00" * int(gap_seconds * RATE)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(gap.join(pieces))


def read_audio(flac: bytes, name: str) -> NDArray[np.int16]:
    """16-bit PCM of a FLAC file, which must be 16 kHz mono."""
    audio, rate = soundfile.read(io.BytesIO(flac), dtype="int16")
    if rate != RATE or audio.ndim != 1:
        raise DatasetError(f"{name} is not 16 kHz mono")
    return audio


def prepare(
    cache: Path,
    *,
    corpus: Corpus = LIBRISPEECH,
    seed: int = SEED,
    fetch: Callable[[str, Path], None] | None = None,
    archives: Path | None = None,
) -> int:
    """Fetch and verify the archive, then write the seeded sample into `cache`.

    The archive is kept in `archives` (default `cache`). Returns the number of clips.
    The sample replaces any earlier one in `cache`.
    """
    cache.mkdir(parents=True, exist_ok=True)
    kept = archives or cache
    kept.mkdir(parents=True, exist_ok=True)
    archive = require_archive(kept, corpus, fetch or download)
    runs = pick(
        scan(archive, unbroken=corpus.unbroken),
        seed,
        corpus.per_band,
        corpus,
    )
    wanted = {u.name for run in runs for u in run}
    audio: dict[str, bytes] = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            name = Path(member.name).name.removesuffix(".flac")
            if member.isfile() and member.name.endswith(".flac") and name in wanted:
                file = tar.extractfile(member)
                assert file  # a regular file
                samples = read_audio(file.read(), name)
                audio[name] = bytes(
                    (trim(samples) if corpus.unbroken else samples).tobytes()
                )
    for old in cache.glob("*.wav"):
        old.unlink()
    manifest = {}
    for run in runs:
        name = clip_name(run)
        write_clip(cache / name, [audio[u.name] for u in run], corpus.gap_seconds)
        manifest[name] = " ".join(u.text for u in run)
    (cache / "manifest.json").write_text(json.dumps(manifest, indent=2))
    (cache / RESULT_NAME_FILE).write_text(corpus.result_file)
    return len(manifest)


@app.command()
def build(
    set_name: Annotated[
        str, typer.Option("--set", help=f"Which set: {', '.join(CORPORA)}.")
    ] = LIBRISPEECH.name,
    cache: Annotated[
        Path | None, typer.Option(help="Where the clip set goes (default by set).")
    ] = None,
    archives: Annotated[
        Path | None,
        typer.Option(
            help="Where the archive is kept (default: in the set's folder); share one folder so sets from one archive download it once."
        ),
    ] = None,
) -> None:
    """Download a LibriSpeech archive, check it and write the sample as a clip set."""
    if set_name not in CORPORA:
        raise typer.BadParameter(f"{set_name} is not one of {', '.join(CORPORA)}")
    corpus = CORPORA[set_name]
    cache = cache or Path(".bench-cache") / corpus.name
    typer.echo(f"{corpus.title}, CC BY 4.0, {corpus.url}")
    try:
        count = prepare(cache, corpus=corpus, archives=archives)
    except DatasetError as refusal:
        typer.echo(str(refusal))
        raise typer.Exit(1) from None
    typer.echo(f"{count} clips in {cache}; run: just bench {cache}")


if __name__ == "__main__":
    app()
