"""The speech models: downloaded once into the vox home, then used offline."""

import shutil
import tarfile
import urllib.request
from collections.abc import Callable
from pathlib import Path

Download = Callable[[str, Path], None]

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models"
SPEECH_MODEL_URL = f"{RELEASES}/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2"
VOICE_MODEL_URL = f"{RELEASES}/silero_vad.onnx"


def download_to(url: str, target: Path) -> None:
    """Fetch `url` into the file `target`."""
    with urllib.request.urlopen(url) as response, target.open("wb") as out:
        shutil.copyfileobj(response, out)


def ensure_voice_model(
    directory: Path, download: Download = download_to, url: str = VOICE_MODEL_URL
) -> Path:
    """The Silero voice detection model in `directory`, downloaded if missing."""
    path = directory / "silero_vad.onnx"
    if not path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        download(url, partial)
        partial.replace(path)
    return path


def ensure_speech_model(
    directory: Path, download: Download = download_to, url: str = SPEECH_MODEL_URL
) -> Path:
    """The folder of the Parakeet v3 int8 model in `directory`, downloaded if missing."""
    folder = directory / "parakeet-v3-int8"
    if (folder / "tokens.txt").exists():
        return folder
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / "parakeet-v3-int8.tar.bz2"
    download(url, archive)
    unpacked = directory / "parakeet-v3-int8.part"
    shutil.rmtree(unpacked, ignore_errors=True)
    with tarfile.open(archive) as tar:
        tar.extractall(unpacked, filter="data")
    archive.unlink()
    # The archive holds one folder; the model's files are directly inside it.
    (inner,) = (p for p in unpacked.iterdir() if p.is_dir())
    inner.replace(folder)
    unpacked.rmdir()
    return folder
