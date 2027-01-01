import dataclasses
import hashlib
import io
import json
import tarfile
import wave
from pathlib import Path

import pytest
import soundfile
from bench import LONG, LONG_LIMIT_SECONDS, SHORT, load_clips
from bench import dataset as dataset_module
from bench.dataset import CORPORA, Corpus, DatasetError, app, prepare
from typer.testing import CliRunner

ROOT = "LibriSpeech/test-clean"


def flac(seconds: float, *, pauses: bool = False) -> bytes:
    """Speech for `seconds`; with `pauses`, as read: silent at both ends and mid-way."""
    rate = 16_000
    if pauses:
        lead, middle, tail = int(0.4 * rate), int(1.2 * rate), int(0.5 * rate)
        said = int(seconds * rate) - lead - middle - tail
        samples = [0.0] * lead + [0.3] * (said // 2) + [0.0] * middle
        samples += [0.3] * (said - said // 2) + [0.0] * tail
    else:
        samples = [0.01] * int(seconds * rate)
    out = io.BytesIO()
    soundfile.write(out, samples, rate, format="FLAC", subtype="PCM_16")
    return out.getvalue()


def make_archive(
    path: Path,
    chapters: dict[str, list[float]],
    root: str = ROOT,
    *,
    pauses: bool = False,
) -> str:
    """A fake corpus: `chapters` maps "speaker-chapter" to its utterance lengths.

    Utterance k of a chapter says "<speaker>-<chapter>-<k> ONE TWO"; returns the sha256.
    """
    with tarfile.open(path, "w:gz") as tar:
        for chapter, lengths in chapters.items():
            speaker, number = chapter.split("-")
            lines = []
            for k, seconds in enumerate(lengths):
                name = f"{chapter}-{k:04d}"
                lines.append(f"{name} WORDS {k} ONE TWO")
                data = flac(seconds, pauses=pauses)
                info = tarfile.TarInfo(f"{root}/{speaker}/{number}/{name}.flac")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            text = ("\n".join(lines) + "\n").encode()
            info = tarfile.TarInfo(f"{root}/{speaker}/{number}/{chapter}.trans.txt")
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text))
    return hashlib.sha256(path.read_bytes()).hexdigest()


# 4 s, 8 s, 12 s, 17 s, 15 s: five bands' worth of short utterances, then runs to join.
CORPUS = {
    "11-22": [4.0, 8.0, 12.0, 17.0, 15.0, 3.0, 9.0, 13.0, 18.0, 14.0] * 4,
    "33-44": [6.0, 7.0, 11.0, 16.0, 22.0, 5.0, 9.0, 12.0, 19.0, 10.0] * 4,
}


def downloader(archive: Path, calls: list[str] | None = None):
    def download(url: str, dest: Path) -> None:
        if calls is not None:
            calls.append(url)
        dest.write_bytes(archive.read_bytes())

    return download


@pytest.fixture
def fake(tmp_path: Path) -> tuple[Path, str]:
    archive = tmp_path / "fake.tar.gz"
    return archive, make_archive(archive, CORPUS)


def small(name: str, sha256: str) -> Corpus:
    """The `name` set as a small fake corpus checks it: three clips to a band."""
    return dataclasses.replace(CORPORA[name], sha256=sha256, per_band=3)


def build(tmp_path: Path, fake: tuple[Path, str], **kwargs) -> Path:
    archive, digest = fake
    cache = tmp_path / "cache"
    prepare(
        cache, corpus=small("librispeech", digest), fetch=downloader(archive), **kwargs
    )
    return cache


def test_a_download_that_fails_its_checksum_is_refused_and_discarded(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    archive, _ = fake
    cache = tmp_path / "cache"
    with pytest.raises(DatasetError):
        prepare(cache, corpus=small("librispeech", "0" * 64), fetch=downloader(archive))
    assert not list(cache.glob("*.tar.gz"))
    assert not (cache / "manifest.json").exists()


def test_an_archive_already_in_the_cache_is_not_downloaded_again(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    archive, digest = fake
    cache = tmp_path / "cache"
    calls: list[str] = []
    for _ in range(2):
        prepare(
            cache,
            corpus=small("librispeech", digest),
            fetch=downloader(archive, calls),
        )
    assert len(calls) == 1


def test_a_cached_archive_that_fails_its_checksum_is_downloaded_again(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    archive, digest = fake
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / CORPORA["librispeech"].archive_name).write_bytes(b"truncated")
    calls: list[str] = []
    prepare(
        cache, corpus=small("librispeech", digest), fetch=downloader(archive, calls)
    )
    assert len(calls) == 1


def test_the_sample_loads_as_a_clip_set_with_the_spoken_words(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    clips = load_clips(build(tmp_path, fake))
    assert clips
    assert all(clip.text and "ONE TWO" in clip.text for clip in clips)
    assert all(0 < clip.seconds <= LONG_LIMIT_SECONDS for clip in clips)


def test_the_sample_spreads_clips_across_every_five_second_band(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    clips = load_clips(build(tmp_path, fake))
    bands = {int(clip.seconds // 5) for clip in clips}
    assert bands == {0, 1, 2, 3, 4, 5, 6, 7}
    assert {clip.bucket for clip in clips} == {SHORT, LONG}


def test_long_clips_join_consecutive_utterances_of_one_chapter(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    manifest = json.loads((build(tmp_path, fake) / "manifest.json").read_text())
    joined = {name: text for name, text in manifest.items() if text.count("WORDS") > 1}
    assert joined
    for text in joined.values():
        ids = [int(word) for word in text.split() if word.isdigit()]
        assert ids == list(range(ids[0], ids[0] + len(ids)))  # in reading order


def test_a_joined_clip_stays_inside_one_chapter(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    manifest = json.loads((build(tmp_path, fake) / "manifest.json").read_text())
    for name in manifest:
        assert name.split("-")[:2] in (["11", "22"], ["33", "44"])


def test_no_utterance_is_used_twice(tmp_path: Path, fake: tuple[Path, str]) -> None:
    manifest = json.loads((build(tmp_path, fake) / "manifest.json").read_text())
    used = [name for name in manifest for name in _members(name)]
    assert len(used) == len(set(used))


def _members(name: str) -> list[str]:
    """The utterances a clip name stands for: `11-22-0003+2.wav` is 0003 and 0004."""
    stem = name.removesuffix(".wav")
    first, _, count = stem.partition("+")
    speaker, chapter, number = first.split("-")
    return [f"{speaker}-{chapter}-{int(number) + k}" for k in range(int(count or 1))]


def test_the_same_seed_gives_the_same_sample_and_another_seed_another(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    first = build(tmp_path / "a", fake, seed=1)
    again = build(tmp_path / "b", fake, seed=1)
    other = build(tmp_path / "c", fake, seed=2)
    assert (first / "manifest.json").read_text() == (
        again / "manifest.json"
    ).read_text()
    assert (first / "manifest.json").read_text() != (
        other / "manifest.json"
    ).read_text()
    name = next(iter(json.loads((first / "manifest.json").read_text())))
    assert (first / name).read_bytes() == (again / name).read_bytes()


def test_clips_are_16_khz_mono_16_bit_wav_files(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    cache = build(tmp_path, fake)
    name = next(iter(json.loads((cache / "manifest.json").read_text())))
    with wave.open(str(cache / name)) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (
            16_000,
            1,
            2,
        )


def test_a_rebuild_replaces_the_old_sample(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    cache = build(tmp_path, fake, seed=1)
    build(tmp_path, fake, seed=2)
    manifest = json.loads((cache / "manifest.json").read_text())
    assert {p.name for p in cache.glob("*.wav")} == set(manifest)


def test_the_cli_builds_the_sample_from_a_cached_archive(
    tmp_path: Path, fake: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, digest = fake
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / CORPORA["librispeech"].archive_name).write_bytes(archive.read_bytes())
    monkeypatch.setitem(CORPORA, "librispeech", small("librispeech", digest))
    done = CliRunner().invoke(app, ["--cache", str(cache)])
    assert done.exit_code == 0
    assert load_clips(cache)


def test_the_cli_exits_one_when_the_checksum_fails(
    tmp_path: Path, fake: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, _ = fake
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / CORPORA["librispeech"].archive_name).write_bytes(archive.read_bytes())
    wrong = dataclasses.replace(CORPORA["librispeech"], sha256="0" * 64)
    monkeypatch.setitem(CORPORA, "librispeech", wrong)
    monkeypatch.setattr(
        dataset_module, "download", lambda url, dest: dest.write_bytes(b"x")
    )
    assert CliRunner().invoke(app, ["--cache", str(cache)]).exit_code == 1


def longest_silence(path: Path) -> float:
    """Seconds of the longest run of digital silence in a WAV file."""
    audio, rate = soundfile.read(path, dtype="int16")
    longest = run = 0
    for sample in audio:
        run = run + 1 if sample == 0 else 0
        longest = max(longest, run)
    return longest / rate


def from_corpus(tmp_path: Path, name: str, root: str, *, pauses: bool = False) -> Path:
    """Build the `name` set from a fake archive laid out under `root`."""
    archive = tmp_path / "fake.tar.gz"
    tmp_path.mkdir(exist_ok=True)
    digest = make_archive(archive, CORPUS, root, pauses=pauses)
    cache = tmp_path / name
    prepare(
        cache,
        corpus=small(name, digest),
        fetch=downloader(archive),
    )
    return cache


def test_the_accented_and_noisy_set_is_built_like_the_first_from_test_other(
    tmp_path: Path,
) -> None:
    cache = from_corpus(tmp_path, "other", "LibriSpeech/test-other")
    clips = load_clips(cache)
    assert {clip.bucket for clip in clips} == {SHORT, LONG}
    assert {int(clip.seconds // 5) for clip in clips} == set(range(8))
    assert all("ONE TWO" in clip.text for clip in clips)


def test_the_unbroken_set_holds_only_clips_of_ten_to_forty_seconds(
    tmp_path: Path,
) -> None:
    clips = load_clips(from_corpus(tmp_path, "unbroken", ROOT, pauses=True))
    assert clips
    assert all(10 <= clip.seconds <= LONG_LIMIT_SECONDS for clip in clips)
    assert {clip.bucket for clip in clips} == {SHORT, LONG}


def test_the_unbroken_set_has_no_pause_as_long_as_half_a_second(
    tmp_path: Path,
) -> None:
    cache = from_corpus(tmp_path, "unbroken", ROOT, pauses=True)
    names = json.loads((cache / "manifest.json").read_text())
    assert names
    assert all(longest_silence(cache / name) < 0.5 for name in names)


def test_the_unbroken_set_keeps_the_words_in_reading_order(tmp_path: Path) -> None:
    cache = from_corpus(tmp_path, "unbroken", ROOT, pauses=True)
    manifest = json.loads((cache / "manifest.json").read_text())
    joined = [text for text in manifest.values() if text.count("WORDS") > 1]
    assert joined
    for text in joined:
        ids = [int(word) for word in text.split() if word.isdigit()]
        assert ids == list(range(ids[0], ids[0] + len(ids)))


def test_the_plain_set_keeps_its_pauses(tmp_path: Path) -> None:
    cache = from_corpus(tmp_path, "librispeech", ROOT, pauses=True)
    names = json.loads((cache / "manifest.json").read_text())
    assert max(longest_silence(cache / name) for name in names) >= 0.5


def test_each_set_names_its_own_result_file(tmp_path: Path) -> None:
    for name, root in [
        ("librispeech", ROOT),
        ("unbroken", ROOT),
        ("other", "LibriSpeech/test-other"),
    ]:
        cache = from_corpus(tmp_path / name, name, root)
        assert (cache / "result-file").read_text() == f"bench-{name}-result.json"


def test_sets_from_one_archive_download_it_once(tmp_path: Path) -> None:
    archive = tmp_path / "fake.tar.gz"
    digest = make_archive(archive, CORPUS, pauses=True)
    calls: list[str] = []
    for name in ("librispeech", "unbroken"):
        prepare(
            tmp_path / name,
            corpus=small(name, digest),
            fetch=downloader(archive, calls),
            archives=tmp_path / "archives",
        )
    assert len(calls) == 1


def test_the_cli_builds_a_named_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "fake.tar.gz"
    digest = make_archive(archive, CORPUS, pauses=True)
    monkeypatch.setitem(CORPORA, "unbroken", small("unbroken", digest))
    monkeypatch.setattr(dataset_module, "download", downloader(archive))
    cache = tmp_path / "cache"
    done = CliRunner().invoke(app, ["--set", "unbroken", "--cache", str(cache)])
    assert done.exit_code == 0
    assert load_clips(cache)


def test_the_cli_refuses_a_set_it_does_not_know(tmp_path: Path) -> None:
    done = CliRunner().invoke(app, ["--set", "nope", "--cache", str(tmp_path)])
    assert done.exit_code == 2
