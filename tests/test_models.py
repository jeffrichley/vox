import tarfile
from pathlib import Path

from vox.models import ensure_speech_model, ensure_voice_model


class Fetcher:
    """A download stand-in that writes a tiny model archive or file and counts calls."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, url: str, target: Path) -> None:
        self.calls += 1
        if target.suffix == ".bz2":
            src = target.parent / "src"
            src.mkdir(exist_ok=True)
            (src / "tokens.txt").write_text("a")
            with tarfile.open(target, "w:bz2") as tar:
                tar.add(src, arcname="model-folder")
        else:
            target.write_bytes(b"onnx")


def test_the_speech_model_downloads_once(tmp_path: Path) -> None:
    fetch = Fetcher()
    first = ensure_speech_model(tmp_path / "m", fetch, "https://x/m.tar.bz2")
    second = ensure_speech_model(tmp_path / "m", fetch, "https://x/m.tar.bz2")
    assert first == second
    assert (first / "tokens.txt").read_text() == "a"
    assert fetch.calls == 1


def test_the_voice_model_downloads_once(tmp_path: Path) -> None:
    fetch = Fetcher()
    first = ensure_voice_model(tmp_path / "m", fetch, "https://x/v.onnx")
    second = ensure_voice_model(tmp_path / "m", fetch, "https://x/v.onnx")
    assert first == second
    assert first.read_bytes() == b"onnx"
    assert fetch.calls == 1
