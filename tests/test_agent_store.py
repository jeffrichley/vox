import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine, ok
from vox.agents import AgentStore

NORMAL = 1


def test_a_commit_does_not_wait_for_the_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[sqlite3.Connection] = []
    connect = sqlite3.connect

    def remembered(path: Path, *, check_same_thread: bool) -> sqlite3.Connection:
        opened.append(connect(path, check_same_thread=check_same_thread))
        return opened[-1]

    monkeypatch.setattr(sqlite3, "connect", remembered)
    store = AgentStore(tmp_path / "agents.sqlite3")
    store.register(harness="", session=None, folder="/w/vox", tty=None, env={})
    (connection,) = opened
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert connection.execute("PRAGMA synchronous").fetchone()[0] == NORMAL
    store.close()


def test_the_file_is_open_before_the_daemon_takes_a_request(
    vox_home: Path, daemon: DaemonThread
) -> None:
    assert (vox_home / "agents.sqlite3").exists()


def test_a_file_that_will_not_open_leaves_the_daemon_running(
    cli: CliRunner, vox_home: Path, fakes: FakeEngine
) -> None:
    (vox_home / "agents.sqlite3").mkdir()
    running = DaemonThread(vox_home, fakes)
    running.start()
    try:
        assert ok(cli, "config", "get", "speaking.voice")["value"] == "anna"
    finally:
        running.stop()


def test_a_file_from_before_the_write_ahead_log_keeps_its_agents(
    tmp_path: Path,
) -> None:
    path = tmp_path / "agents.sqlite3"
    store = AgentStore(path)
    agent, _ = store.register(
        harness="", session=None, folder="/w/vox", tty=None, env={}
    )
    store.close()
    old = sqlite3.connect(path)
    assert old.execute("PRAGMA journal_mode = DELETE").fetchone()[0] == "delete"
    old.close()
    again = AgentStore(path)
    assert again.get(agent.id) == agent
    again.close()
