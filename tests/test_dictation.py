import json

from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine, ok
from vox.cli import app


def test_start_returns_an_id_stop_returns_the_text_and_text_repeats_it(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.speech_to_text.text = "hello there"
    fakes.audio_in.chunks = [b"\x01\x00", b"\x02\x00"]
    started = ok(cli, "start")
    stopped = ok(cli, "stop")
    assert started["dictation_id"] == stopped["dictation_id"] != ""
    assert stopped["text"] == "hello there"
    assert fakes.speech_to_text.heard == [b"\x01\x00\x02\x00"]
    assert ok(cli, "text")["text"] == "hello there"


def test_stop_without_json_prints_just_the_text(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.speech_to_text.text = "plain words"
    fakes.audio_in.chunks = [b"\x01\x00"]
    cli.invoke(app, ["start"])
    assert cli.invoke(app, ["stop"]).output.strip() == "plain words"
    assert cli.invoke(app, ["text"]).output.strip() == "plain words"


def test_text_before_any_dictation_is_empty(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    assert ok(cli, "text")["text"] == ""


def test_silence_gives_empty_text_without_transcribing(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.voice_detector.silent = True
    fakes.audio_in.chunks = [b"\x00\x00"]
    cli.invoke(app, ["start"])
    assert ok(cli, "stop")["text"] == ""
    assert fakes.speech_to_text.heard == []


def test_starting_while_a_dictation_runs_fails_mic_busy(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    ok(cli, "start")
    result = cli.invoke(app, ["start", "--json"])
    assert result.exit_code != 0
    assert json.loads(result.output)["error"]["kind"] == "mic_busy"


def test_stop_with_no_dictation_is_refused(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = cli.invoke(app, ["stop", "--json"])
    assert result.exit_code != 0
    assert json.loads(result.output)["error"]["kind"] == "invalid_request"


def test_missing_mic_permission_fails_mic_permission_needed(
    cli: CliRunner, vox_home, fakes: FakeEngine
) -> None:
    fakes.audio_in.deny = True
    running = DaemonThread(vox_home, fakes)
    running.start()
    try:
        result = cli.invoke(app, ["start", "--json"])
        assert result.exit_code != 0
        assert json.loads(result.output)["error"]["kind"] == "mic_permission_needed"
        fakes.audio_in.deny = False
        assert cli.invoke(app, ["start", "--json"]).exit_code == 0
    finally:
        running.stop()


def test_the_mic_opens_once_at_daemon_start_not_per_dictation(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    assert fakes.audio_in.opened == 1
    for _ in range(2):
        ok(cli, "start")
        ok(cli, "stop")
    assert fakes.audio_in.opened == 1


def test_models_load_once_at_daemon_start(
    daemon: DaemonThread, fakes: FakeEngine, cli: CliRunner
) -> None:
    ok(cli, "start")
    ok(cli, "stop")
    assert fakes.speech_to_text.prepared == 1
    assert fakes.voice_detector.prepared == 1


def test_status_shows_the_mic_recording_during_a_dictation(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    ok(cli, "start")
    assert ok(cli, "status")["mic"] == "recording"
    ok(cli, "stop")
    assert ok(cli, "status")["mic"] == "idle"
