import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread
from vox.cli import app


def run(cli: CliRunner, *args: str) -> tuple[int, dict[str, Any]]:
    result = cli.invoke(app, [*args, "--json"])
    return result.exit_code, json.loads(result.output)


def ok(cli: CliRunner, *args: str) -> dict[str, Any]:
    code, reply = run(cli, *args)
    assert code == 0, reply
    return reply


def until(condition: Callable[[], object], seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.01)


@pytest.fixture
def agent(cli: CliRunner, daemon: DaemonThread) -> str:
    """An agent named `vox`, with agents allowed."""
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    return str(ok(cli, "agent", "register", "--folder", "/work/vox")["agent_id"])


def say(cli: CliRunner, agent: str, text: str = "tests pass") -> dict[str, Any]:
    return ok(cli, "say", "--agent", agent, text)


# --- say --------------------------------------------------------------------------


def test_say_returns_an_id_at_once_and_speaks_with_the_agents_name_first(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    daemon.fakes.speech_out.hold = True
    reply = say(cli, agent)
    assert reply["id"]
    assert reply["dropped"] is False
    until(lambda: daemon.fakes.speech_out.spoken)  # still "playing": say did not wait
    assert daemon.fakes.speech_out.texts == ["vox here: tests pass"]
    daemon.fakes.speech_out.release()


def test_the_name_is_left_off_when_the_person_turns_it_off(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    ok(cli, "config", "set", "speaking.say_name_first", "false")
    say(cli, agent)
    until(lambda: daemon.fakes.speech_out.spoken)
    assert daemon.fakes.speech_out.texts == ["tests pass"]


def test_say_needs_agents_allowed_and_a_known_agent(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    assert run(cli, "say", "--agent", "x", "hi")[1]["error"]["kind"] == (
        "agents_not_allowed"
    )
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    assert run(cli, "say", "--agent", "nobody", "hi")[1]["error"]["kind"] == (
        "unknown_agent"
    )


def test_an_update_too_long_to_be_short_is_refused(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    code, reply = run(cli, "say", "--agent", agent, "x" * 501)
    assert code != 0
    assert reply["error"]["kind"] == "invalid_request"


def test_nothing_is_spoken_when_speaking_is_off(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    ok(cli, "config", "set", "speaking.enabled", "false")
    assert say(cli, agent)["dropped"] is True
    assert daemon.fakes.speech_out.spoken == []


# --- voices -----------------------------------------------------------------------


def test_the_default_voice_is_anna(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    say(cli, agent)
    until(lambda: daemon.fakes.speech_out.spoken)
    assert daemon.fakes.speech_out.spoken[0][1] == "anna"


def test_a_picked_voice_is_prepared_ahead_of_its_first_play(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    ok(cli, "config", "set", "speaking.voice", "eve")
    until(lambda: "eve" in daemon.fakes.speech_out.prepared)
    assert daemon.fakes.speech_out.spoken == []
    say(cli, agent)
    until(lambda: daemon.fakes.speech_out.spoken)
    assert daemon.fakes.speech_out.spoken[0][1] == "eve"


def test_a_voice_file_setting_is_honoured(
    cli: CliRunner, daemon: DaemonThread, agent: str, tmp_path: Path
) -> None:
    saved = tmp_path / "mine.safetensors"
    saved.write_bytes(b"x")
    ok(cli, "config", "set", "speaking.voice_file", str(saved))
    say(cli, agent)
    until(lambda: daemon.fakes.speech_out.spoken)
    assert daemon.fakes.speech_out.spoken[0][1] == str(saved)


@pytest.mark.parametrize("name", ["cosette", "jean"])
def test_a_voice_vox_never_ships_is_not_spoken_and_the_person_is_told(
    cli: CliRunner, daemon: DaemonThread, agent: str, name: str
) -> None:
    ok(cli, "config", "set", "speaking.voice", name)
    say(cli, agent)
    until(lambda: daemon.fakes.display.notices)
    assert daemon.fakes.speech_out.spoken == []


def test_a_voice_that_cannot_speak_is_a_notice_and_the_queue_goes_on(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    daemon.fakes.speech_out.fail = "no program"
    say(cli, agent, "one")
    until(lambda: daemon.fakes.display.notices)
    daemon.fakes.speech_out.fail = None
    say(cli, agent, "two")
    until(lambda: daemon.fakes.speech_out.spoken)
    assert daemon.fakes.speech_out.texts == ["vox here: two"]


# --- one at a time, and the mic -----------------------------------------------------


def test_replies_play_one_at_a_time_in_order(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    daemon.fakes.speech_out.hold = True
    say(cli, agent, "first")
    until(lambda: daemon.fakes.speech_out.spoken)
    say(cli, agent, "second")
    time.sleep(0.2)
    assert daemon.fakes.speech_out.texts == ["vox here: first"]  # second waits its turn
    daemon.fakes.speech_out.release()
    until(lambda: len(daemon.fakes.speech_out.spoken) == 2)
    assert daemon.fakes.speech_out.texts[1] == "vox here: second"


def test_a_reply_waits_while_the_person_is_dictating(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    ok(cli, "start")
    say(cli, agent)
    time.sleep(0.3)
    assert daemon.fakes.speech_out.spoken == []
    ok(cli, "stop")
    until(lambda: daemon.fakes.speech_out.spoken)


def test_the_mic_is_closed_while_vox_speaks_and_reopened_after(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    mic = daemon.fakes.audio_in
    assert mic.is_open
    say(cli, agent)
    until(lambda: daemon.fakes.speech_out.spoken)
    until(lambda: mic.is_open)  # back on once the queue is empty
    assert daemon.fakes.speech_out.mic_closed_while_speaking == [True]


# --- mute -------------------------------------------------------------------------


def test_status_shows_mute(cli: CliRunner, daemon: DaemonThread) -> None:
    assert ok(cli, "status")["muted"] is False
    assert ok(cli, "mute")["muted"] is True
    assert ok(cli, "status")["muted"] is True
    assert ok(cli, "unmute")["muted"] is False
    assert ok(cli, "status")["muted"] is False


def test_updates_sent_while_muted_are_dropped_not_played_later(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    ok(cli, "mute")
    assert say(cli, agent)["dropped"] is True
    ok(cli, "unmute")
    time.sleep(0.2)
    assert daemon.fakes.speech_out.spoken == []
    say(cli, agent, "after")
    until(lambda: daemon.fakes.speech_out.spoken)
    assert daemon.fakes.speech_out.texts == ["vox here: after"]


def test_muting_cuts_what_plays_and_drops_what_waits(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    out = daemon.fakes.speech_out
    out.hold = True
    say(cli, agent, "playing")
    until(lambda: out.spoken)
    say(cli, agent, "waiting")
    ok(cli, "mute")
    until(lambda: out.stops)
    time.sleep(0.2)
    assert out.texts == ["vox here: playing"]


def test_mute_survives_a_restart_and_is_not_in_the_config_file(
    cli: CliRunner, daemon: DaemonThread, vox_home: Path
) -> None:
    ok(cli, "mute")
    daemon.stop()
    assert "mute" not in "".join(
        p.read_text() for p in (vox_home / "config").rglob("*") if p.is_file()
    )
    again = DaemonThread(vox_home, daemon.fakes)
    again.start()
    try:
        assert ok(cli, "status")["muted"] is True
    finally:
        again.stop()


def test_speech_is_never_a_setting_an_agent_could_use_to_unmute(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    ok(cli, "mute")
    keys = ok(cli, "config", "list")["settings"]
    assert not [key for key in keys if "mute" in key]
