import re
from pathlib import Path

from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.cli import app

ROOT = Path(__file__).parent.parent

STATEMENT = (
    "vox runs on your machine. Your voice is turned into text locally and the audio "
    "is never saved. vox sends nothing about you or your use anywhere: no analytics, "
    "no crash reports, no account. It goes online only to download its speech model "
    "once and to check for updates, which you can turn off. Text waiting for your "
    "agents is kept on your machine for 7 days, then deleted."
)

# The modules that reach the network: the model download and the update check. The
# connection and client modules talk to the local Daemon only.
ONLINE = {"models.py", "updates.py"}
# pocket.py speaks to the speech program over 127.0.0.1 only; the program's own model
# download is the one this statement already names.
LOCAL_ONLY = {"pocket.py"}
NETWORK_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+(?:urllib\.request|http\.client|requests|httpx|aiohttp|ftplib|smtplib|websockets?)\b",
    re.MULTILINE,
)


def test_readme_carries_the_privacy_statement() -> None:
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert STATEMENT in readme


def test_only_the_model_download_and_update_check_reach_the_network() -> None:
    online = {
        p.name
        for p in (ROOT / "src" / "vox").glob("*.py")
        if NETWORK_IMPORT.search(p.read_text(encoding="utf-8"))
    }
    assert online - LOCAL_ONLY == ONLINE


def test_audio_is_never_written_to_disk(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine, vox_home: Path
) -> None:
    audio = bytes(range(1, 200)) * 4
    fakes.audio_in.chunks = [audio]
    fakes.speech_to_text.text = "hello"
    cli.invoke(app, ["config", "set", "daemon.log_level", "debug"])
    cli.invoke(app, ["start"])
    cli.invoke(app, ["stop"])
    daemon.stop()
    for path in vox_home.rglob("*"):
        if path.is_file():
            assert audio[:64] not in path.read_bytes(), path
