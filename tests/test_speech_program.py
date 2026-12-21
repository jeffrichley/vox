import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from vox import speech_program
from vox.engine import SpeechError


def archive(asset: speech_program.Asset, into: Path) -> str:
    """Write a tarball holding the program; returns its hash."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        data = b"#!/bin/sh\n"
        info = tarfile.TarInfo(f"{asset.name}/pocket-tts")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    into.write_bytes(buffer.getvalue())
    return hashlib.sha256(buffer.getvalue()).hexdigest()


def locate(directory: Path, **kwargs: object) -> Path:
    defaults: dict[str, object] = {
        "env": {},
        "which": lambda _: None,
        "system": "darwin",
        "machine": "arm64",
    }
    return speech_program.locate_program(directory, **{**defaults, **kwargs})  # type: ignore[arg-type]


def test_a_program_the_person_points_at_wins(tmp_path: Path) -> None:
    mine = tmp_path / "pocket-tts"
    mine.write_text("x")
    assert locate(tmp_path, env={speech_program.PROGRAM_ENV: str(mine)}) == mine


def test_a_missing_pointed_program_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(SpeechError):
        locate(tmp_path, env={speech_program.PROGRAM_ENV: str(tmp_path / "gone")})


def test_an_installed_program_is_used_before_any_download(tmp_path: Path) -> None:
    def never(url: str, target: Path) -> None:
        raise AssertionError("downloaded")

    assert locate(tmp_path, which=lambda _: "/usr/bin/pocket-tts", download=never) == (
        Path("/usr/bin/pocket-tts")
    )


def test_the_pinned_release_is_downloaded_checked_and_unpacked_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = speech_program.ASSETS[("darwin", "arm64")]
    built = tmp_path / "built.tar.gz"
    asset = speech_program.Asset(real.name, archive(real, built))
    monkeypatch.setitem(speech_program.ASSETS, ("darwin", "arm64"), asset)
    asked: list[str] = []

    def download(url: str, target: Path) -> None:
        asked.append(url)
        target.write_bytes(built.read_bytes())

    program = locate(tmp_path / "home", download=download)
    assert program.is_file()
    assert program == locate(
        tmp_path / "home", download=download
    )  # second time: no download
    assert asked == [asset.url]


def test_a_download_with_the_wrong_checksum_is_never_run(tmp_path: Path) -> None:
    def download(url: str, target: Path) -> None:
        target.write_bytes(b"not the program")

    with pytest.raises(SpeechError, match="checksum"):
        locate(tmp_path, download=download)
    assert not list(tmp_path.glob("**/pocket-tts"))


def test_a_machine_with_no_checked_release_says_how_to_bring_one(
    tmp_path: Path,
) -> None:
    with pytest.raises(SpeechError, match=speech_program.PROGRAM_ENV):
        locate(tmp_path, system="linux", machine="x86_64")
