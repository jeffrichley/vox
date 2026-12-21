import asyncio
import json
from pathlib import Path

from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox import updates
from vox.cli import app
from vox.connection import Endpoint
from vox.daemon import Daemon


class Recorder:
    """A fetch that records what it was told and answers `latest`."""

    def __init__(self, latest: str | None = "9.9.9", fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.latest = latest
        self.fail = fail

    def __call__(self, version: str, os_name: str) -> str | None:
        self.calls.append((version, os_name))
        if self.fail:
            raise OSError("offline")
        return self.latest


def make(vox_home: Path, fakes: FakeEngine, fetch: Recorder | None) -> Daemon:
    return Daemon(
        fakes.engine(), Endpoint.for_home(vox_home), fetch_latest=fetch, poll_seconds=1
    )


def check(daemon: Daemon) -> None:
    asyncio.run(daemon.check_for_update_if_due())


def test_check_sends_only_version_and_os(vox_home: Path, fakes: FakeEngine) -> None:
    fetch = Recorder()
    check(make(vox_home, fakes, fetch))
    (version, os_name) = fetch.calls[0]
    assert version
    assert os_name == updates.os_name()


def test_check_runs_at_most_daily(vox_home: Path, fakes: FakeEngine) -> None:
    fetch = Recorder()
    daemon = make(vox_home, fakes, fetch)
    check(daemon)
    fakes.clock.advance(3600 * 23)
    check(daemon)
    assert len(fetch.calls) == 1
    fakes.clock.advance(3600 * 2)
    check(daemon)
    assert len(fetch.calls) == 2


def test_check_is_daily_across_daemon_restarts(
    vox_home: Path, fakes: FakeEngine
) -> None:
    fetch = Recorder()
    check(make(vox_home, fakes, fetch))
    check(make(vox_home, fakes, fetch))
    assert len(fetch.calls) == 1


def test_a_setting_turns_the_check_off(vox_home: Path, fakes: FakeEngine) -> None:
    fetch = Recorder()
    daemon = make(vox_home, fakes, fetch)
    daemon.settings.set("daemon.check_for_updates", False, who="test")
    check(daemon)
    assert fetch.calls == []


def test_the_check_is_on_by_default(vox_home: Path, fakes: FakeEngine) -> None:
    daemon = make(vox_home, fakes, Recorder())
    assert daemon.settings.current.daemon.check_for_updates is True


def test_no_fetcher_means_no_network(vox_home: Path, fakes: FakeEngine) -> None:
    daemon = make(vox_home, fakes, None)
    check(daemon)
    assert daemon.update_available is None


def test_a_failed_check_is_quiet_and_retried_tomorrow(
    vox_home: Path, fakes: FakeEngine
) -> None:
    fetch = Recorder(fail=True)
    daemon = make(vox_home, fakes, fetch)
    check(daemon)
    assert daemon.update_available is None
    fakes.clock.advance(3600 * 25)
    check(daemon)
    assert len(fetch.calls) == 2


def test_status_reports_a_newer_version(
    cli: CliRunner, vox_home: Path, fakes: FakeEngine
) -> None:
    daemon = make(vox_home, fakes, Recorder("99.0.0"))
    check(daemon)
    assert daemon.update_available == "99.0.0"


def test_status_json_has_update_available(cli: CliRunner, daemon: DaemonThread) -> None:
    reply = json.loads(cli.invoke(app, ["status", "--json"]).output)
    assert reply["update_available"] is None


def test_newer_compares_dotted_numbers() -> None:
    assert updates.newer("0.10.0", "0.9.0")
    assert not updates.newer("0.3.0", "0.3.0")
    assert not updates.newer("0.2.0", "0.3.0")
