import logging
import time
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox import logs
from vox.cli import app

SECRET = "my secret salary is forty thousand"


def dictate(cli: CliRunner, fakes: FakeEngine) -> None:
    fakes.audio_in.chunks = [b"\x01\x02" * 100]
    fakes.speech_to_text.text = SECRET
    assert cli.invoke(app, ["start"]).exit_code == 0
    assert cli.invoke(app, ["stop"]).exit_code == 0


def log_text(vox_home: Path) -> str:
    return "\n".join(p.read_text() for p in (vox_home / "logs").glob("daemon.log*"))


def test_log_holds_events_and_timings_but_never_the_text(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine, vox_home: Path
) -> None:
    dictate(cli, fakes)
    daemon.stop()
    written = log_text(vox_home)
    assert "dictation" in written
    assert "ms" in written
    assert SECRET not in written
    assert "forty" not in written


def test_log_holds_the_settings_audit(
    cli: CliRunner, daemon: DaemonThread, vox_home: Path
) -> None:
    cli.invoke(app, ["config", "set", "speaking.voice", "alba"])
    daemon.stop()
    written = log_text(vox_home)
    assert "speaking.voice" in written
    assert "cli" in written


def test_debug_level_may_log_text_and_says_so(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine, vox_home: Path
) -> None:
    result = cli.invoke(app, ["config", "set", "daemon.log_level", "debug"])
    assert "text" in result.output
    dictate(cli, fakes)
    daemon.stop()
    written = log_text(vox_home)
    assert SECRET in written
    assert "may be logged" in written


def test_debug_is_off_by_default(daemon: DaemonThread) -> None:
    assert daemon.daemon.settings.current.daemon.log_level == "info"


def test_log_rotates_daily_and_keeps_seven_days(tmp_path: Path) -> None:
    handle = logs.attach(tmp_path, "info")
    try:
        (handler,) = [
            h for h in handle.handlers if isinstance(h, TimedRotatingFileHandler)
        ]
        assert handler.when == "MIDNIGHT"
        assert handler.backupCount == 7
    finally:
        handle.close()


def test_attach_detaches_its_handler_on_close(tmp_path: Path) -> None:
    before = list(logging.getLogger("vox").handlers)
    logs.attach(tmp_path, "info").close()
    assert logging.getLogger("vox").handlers == before


def test_a_crash_in_an_operation_is_written_locally_without_its_message(
    cli: CliRunner,
    daemon: DaemonThread,
    fakes: FakeEngine,
    vox_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(audio: bytes) -> str:
        raise RuntimeError(SECRET)

    monkeypatch.setattr(fakes.speech_to_text, "transcribe", boom)
    fakes.audio_in.chunks = [b"\x01\x02" * 100]
    cli.invoke(app, ["start"])
    result = cli.invoke(app, ["stop", "--json"])
    assert result.exit_code == 1
    assert '"internal_error"' in result.output
    (crash,) = (vox_home / "logs" / "crashes").glob("crash-*.txt")
    body = crash.read_text()
    assert "RuntimeError" in body
    assert "boom" in body
    assert SECRET not in body
    assert SECRET not in log_text(vox_home)


def test_daemon_start_and_stop_are_events(daemon: DaemonThread, vox_home: Path) -> None:
    time.sleep(0.05)
    daemon.stop()
    written = log_text(vox_home)
    assert "daemon started" in written
    assert "daemon stopped" in written
