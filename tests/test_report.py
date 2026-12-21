import json
import zipfile
from pathlib import Path, PureWindowsPath

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.cli import app
from vox.report import _hide_home

SECRET = "the merger closes on friday"


def bundle(cli: CliRunner, tmp_path: Path) -> dict[str, str]:
    out = tmp_path / "report.zip"
    result = cli.invoke(app, ["report", "--output", str(out)])
    assert result.exit_code == 0, result.output
    with zipfile.ZipFile(out) as z:
        return {name: z.read(name).decode() for name in z.namelist()}


def dictate_and_crash(
    cli: CliRunner, fakes: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    fakes.audio_in.chunks = [b"\x01\x02" * 100]
    fakes.speech_to_text.text = SECRET
    cli.invoke(app, ["config", "set", "daemon.log_level", "debug"])
    cli.invoke(app, ["start"])
    cli.invoke(app, ["stop"])

    def boom(audio: bytes) -> str:
        raise RuntimeError(SECRET)

    monkeypatch.setattr(fakes.speech_to_text, "transcribe", boom)
    fakes.audio_in.chunks = [b"\x01\x02" * 100]
    cli.invoke(app, ["start"])
    cli.invoke(app, ["stop"])


def test_report_has_no_transcribed_or_spoken_text_even_after_debug_and_a_crash(
    cli: CliRunner,
    daemon: DaemonThread,
    fakes: FakeEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dictate_and_crash(cli, fakes, monkeypatch)
    daemon.stop()
    files = bundle(cli, tmp_path)
    assert any(name.startswith("logs/") for name in files)
    assert any(name.startswith("crashes/") for name in files)
    assert SECRET not in "".join(files.values())
    assert "merger" not in "".join(files.values())


def test_report_says_which_vox_and_os_and_the_settings(
    cli: CliRunner, tmp_path: Path
) -> None:
    files = bundle(cli, tmp_path)
    assert "vox" in files["info.txt"]
    assert json.loads(files["settings.json"])["daemon"]["log_level"] == "info"


def test_report_needs_no_running_daemon_and_names_the_file(
    cli: CliRunner, tmp_path: Path
) -> None:
    out = tmp_path / "r.zip"
    result = cli.invoke(app, ["report", "--output", str(out)])
    assert result.exit_code == 0
    assert "r.zip" in result.output
    assert out.exists()


def test_report_hides_the_home_folder_name(
    cli: CliRunner,
    daemon: DaemonThread,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "someone-zq"
    monkeypatch.setattr(Path, "home", lambda: home)
    cli.invoke(app, ["config", "set", "speaking.voice_file", str(home / "v.wav")])
    daemon.stop()
    assert "someone-zq" not in "".join(bundle(cli, tmp_path).values())


def test_a_windows_home_is_hidden_as_json_writes_it() -> None:
    home = PureWindowsPath("C:/Users/someone")
    written = json.dumps({"voice_file": str(home / "v.wav")})
    assert "someone" not in _hide_home(written, home)
