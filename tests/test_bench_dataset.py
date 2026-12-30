import hashlib
import io
import json
import tarfile
import wave
from pathlib import Path

import pytest
import soundfile
from bench import LONG, LONG_LIMIT_SECONDS, SHORT, load_clips, misses
from bench import dataset as dataset_module
from bench.dataset import DatasetError, app, prepare
from typer.testing import CliRunner

ROOT = "LibriSpeech/test-clean"


def flac(seconds: float) -> bytes:
    out = io.BytesIO()
    soundfile.write(
        out, [0.01] * int(seconds * 16_000), 16_000, format="FLAC", subtype="PCM_16"
    )
    return out.getvalue()


def make_archive(path: Path, chapters: dict[str, list[float]]) -> str:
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
                data = flac(seconds)
                info = tarfile.TarInfo(f"{ROOT}/{speaker}/{number}/{name}.flac")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            text = ("\n".join(lines) + "\n").encode()
            info = tarfile.TarInfo(f"{ROOT}/{speaker}/{number}/{chapter}.trans.txt")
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


def build(tmp_path: Path, fake: tuple[Path, str], **kwargs) -> Path:
    archive, digest = fake
    cache = tmp_path / "cache"
    prepare(
        cache,
        sha256=digest,
        fetch=downloader(archive),
        per_band=kwargs.pop("per_band", 3),
        **kwargs,
    )
    return cache


def test_a_download_that_fails_its_checksum_is_refused_and_discarded(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    archive, _ = fake
    cache = tmp_path / "cache"
    with pytest.raises(DatasetError):
        prepare(cache, sha256="0" * 64, fetch=downloader(archive), per_band=3)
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
            sha256=digest,
            fetch=downloader(archive, calls),
            per_band=3,
        )
    assert len(calls) == 1


def test_a_cached_archive_that_fails_its_checksum_is_downloaded_again(
    tmp_path: Path, fake: tuple[Path, str]
) -> None:
    archive, digest = fake
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / dataset_module.ARCHIVE_NAME).write_bytes(b"truncated")
    calls: list[str] = []
    prepare(cache, sha256=digest, fetch=downloader(archive, calls), per_band=3)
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
    for name, text in manifest.items():
        assert name.split("-")[:2] == ["11", "22"] or name.split("-")[:2] == [
            "33",
            "44",
        ]
        assert text.startswith("WORDS")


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


def test_the_dataset_is_a_view_and_its_wer_never_moves_the_bars() -> None:
    result = {
        "barge_in": {"n": 3, "p50": 20, "p90": 30},
        "buckets": {
            SHORT: {"n": 3, "p50": 100, "p90": 200},
            LONG: {"n": 3, "p50": 400, "p90": 500},
        },
        "word_error_rate": {SHORT: 0.9, LONG: 0.9},
    }
    assert misses(result) == []


def test_the_cli_builds_the_sample_from_a_cached_archive(
    tmp_path: Path, fake: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, digest = fake
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / dataset_module.ARCHIVE_NAME).write_bytes(archive.read_bytes())
    monkeypatch.setattr(dataset_module, "ARCHIVE_SHA256", digest)
    monkeypatch.setattr(dataset_module, "PER_BAND", 3)
    done = CliRunner().invoke(app, ["--cache", str(cache)])
    assert done.exit_code == 0
    assert load_clips(cache)


def test_the_cli_exits_one_when_the_checksum_fails(
    tmp_path: Path, fake: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, _ = fake
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / dataset_module.ARCHIVE_NAME).write_bytes(archive.read_bytes())
    monkeypatch.setattr(dataset_module, "ARCHIVE_SHA256", "0" * 64)
    monkeypatch.setattr(
        dataset_module, "download", lambda url, dest: dest.write_bytes(b"x")
    )
    assert CliRunner().invoke(app, ["--cache", str(cache)]).exit_code == 1
