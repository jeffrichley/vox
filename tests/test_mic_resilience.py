import json
import threading
import time

from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine, wait_for
from vox.cli import app
from vox.engine import Cue


def run_json(cli: CliRunner, *args: str) -> dict:
    return json.loads(cli.invoke(app, [*args, "--json"]).output)


def test_listening_shows_only_once_real_audio_arrives(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.audio_in.hears = False
    run_json(cli, "start")
    time.sleep(0.1)
    assert not fakes.display.indicator_live
    assert Cue.START not in fakes.display.cues
    fakes.audio_in.hears = True
    wait_for(lambda: fakes.display.indicator_live)
    assert fakes.display.cues == [Cue.START]


def test_a_dictation_that_ends_before_audio_arrives_never_shows_listening(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.audio_in.hears = False
    run_json(cli, "start")
    run_json(cli, "stop")
    fakes.audio_in.hears = True
    time.sleep(0.1)
    assert fakes.display.indicator_changes == []
    assert fakes.display.cues == []


def test_a_bluetooth_mic_keeps_recording_for_its_delay_after_release(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.audio_in.delay = 0.15
    run_json(cli, "start")
    began = time.monotonic()
    run_json(cli, "stop")
    assert time.monotonic() - began >= 0.15
    assert fakes.audio_in.kept_for >= 0.15


def test_another_mic_gets_no_wait_after_release(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    run_json(cli, "start")
    run_json(cli, "stop")
    assert fakes.audio_in.kept_for < 0.15


def test_the_next_dictation_works_after_the_mic_was_lost(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.speech_to_text.text = "back again"
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.audio_in.lost = True
    run_json(cli, "start")
    assert run_json(cli, "stop")["text"] == "back again"
    assert fakes.audio_in.recovered == 1


def test_a_mic_that_cannot_come_back_fails_mic_permission_needed(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.audio_in.lost = True
    fakes.audio_in.deny = True
    result = cli.invoke(app, ["start", "--json"])
    assert result.exit_code != 0
    assert json.loads(result.output)["error"]["kind"] == "mic_permission_needed"
    fakes.audio_in.deny = False
    assert cli.invoke(app, ["start", "--json"]).exit_code == 0


def test_the_mic_closes_only_after_a_delivery_in_flight_is_done(
    cli: CliRunner, vox_home, fakes: FakeEngine
) -> None:
    fakes.audio_in.delay = 0.3
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.speech_to_text.text = "last words"
    running = DaemonThread(vox_home, fakes)
    running.start()
    run_json(cli, "start")
    stopping = []
    thread = threading.Thread(target=lambda: stopping.append(run_json(cli, "stop")))
    thread.start()
    wait_for(lambda: not fakes.audio_in.recording or fakes.audio_in.delay)
    time.sleep(0.05)
    running.stop()
    thread.join(timeout=10)
    assert stopping and stopping[0]["text"] == "last words"
    assert fakes.audio_in.closed == 1
