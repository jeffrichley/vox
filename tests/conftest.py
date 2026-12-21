"""Suite-wide fixtures: the environment pinned once, the CLI runner, the fake Daemon."""

import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine


@pytest.fixture(autouse=True)
def vox_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A private, short vox home (Unix socket paths are length-limited)."""
    home = Path(tempfile.mkdtemp(prefix="vox"))
    monkeypatch.setenv("VOX_HOME", str(home))
    monkeypatch.setenv("VOX_CONFIG_HOME", str(home / "config"))
    monkeypatch.setenv("VOX_LOG_HOME", str(home / "logs"))
    yield home
    shutil.rmtree(home, ignore_errors=True)


@pytest.fixture(autouse=True)
def _pinned_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "120")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("CI", raising=False)
    yield


@pytest.fixture
def cli() -> CliRunner:
    """Runs `vox` in-process; with no `daemon` fixture, no Daemon is running."""
    return CliRunner()


@pytest.fixture
def fakes() -> FakeEngine:
    """The fake Engine parts, to steer before or after the Daemon starts."""
    return FakeEngine()


@pytest.fixture
def daemon(vox_home: Path, fakes: FakeEngine) -> Iterator[DaemonThread]:
    """A running Daemon whose Engine parts are all fakes."""
    running = DaemonThread(vox_home, fakes)
    running.start()
    yield running
    running.stop()
