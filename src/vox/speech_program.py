"""Finding Pocket TTS's Rust program.

A copy the person points at or has installed, else the pinned release, downloaded
once into the vox home and checked by its hash.
"""

import hashlib
import os
import platform
import shutil
import sys
import tarfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from vox.engine import SpeechError
from vox.models import Download, download_to

PROGRAM_ENV = "VOX_POCKET_TTS"
"""Names a Pocket TTS program to use instead of looking further."""

RELEASE = "https://github.com/kyutai-labs/pocket-tts/releases/download/v4.0.1"


@dataclass(frozen=True)
class Asset:
    """One pinned release archive of the program."""

    name: str
    sha256: str

    @property
    def url(self) -> str:
        """Where the archive is downloaded from."""
        return f"{RELEASE}/{self.name}.tar.gz"


ASSETS: dict[tuple[str, str], Asset] = {
    ("darwin", "arm64"): Asset(
        "pocket-tts-3.3.0-aarch64-apple-darwin",
        "ee9ca6c7c000ee72c5846e3a8ba01d08f56636d94a614d2259c3f12b8fd69afa",
    ),
}
"""The release archives vox has checked, by OS and machine. Others are not run yet."""


def locate_program(  # noqa: PLR0913  # each is one injectable seam, keyword-only
    directory: Path,
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    download: Download = download_to,
    system: str = sys.platform,
    machine: str | None = None,
) -> Path:
    """The program's path, downloading the pinned release into `directory` if needed.

    Order: `$VOX_POCKET_TTS`, a `pocket-tts` on the PATH, the copy already in
    `directory`, then the download. Raises SpeechError if there is none to be had.
    """
    given = (os.environ if env is None else env).get(PROGRAM_ENV)
    if given:
        if not Path(given).is_file():
            raise SpeechError(
                f"{PROGRAM_ENV} points at `{given}`, which is not a file."
            )
        return Path(given)
    if found := which("pocket-tts"):
        return Path(found)
    asset = ASSETS.get((system, machine or platform.machine().lower()))
    if asset is None:
        raise SpeechError(
            f"vox has no speech program for {system} yet. Install Pocket TTS and set "
            f"{PROGRAM_ENV} to its `pocket-tts` file."
        )
    program = directory / asset.name / "pocket-tts"
    if program.exists():
        return program
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / f"{asset.name}.tar.gz"
    download(asset.url, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != asset.sha256:
        archive.unlink()
        raise SpeechError(
            "The speech program's checksum is wrong; vox will not run it."
        )
    with tarfile.open(archive) as tar:
        tar.extractall(directory, filter="data")
    archive.unlink()
    program.chmod(0o755)
    return program
