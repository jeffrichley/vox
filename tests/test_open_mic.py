"""Speaking Questions, the open mic after them, and Barge-in (seam: the CLI + fakes)."""

import json
import time
from collections.abc import Callable
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread
from vox.cli import app

SPEECH = b"\x01\x00" * 8000  # one detector window
QUIET = b"\x00\x00" * 8000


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
        time.sleep(0.005)


@pytest.fixture
def agent(cli: CliRunner, daemon: DaemonThread) -> str:
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    return str(ok(cli, "agent", "register", "--folder", "/work/travel")["agent_id"])


def ask(cli: CliRunner, agent: str, *more: str, text: str = "Which hotel?") -> str:
    return str(ok(cli, "ask", text, "--agent", agent, *more)["question_id"])


def test_ask_speaks_the_question_with_the_agents_name_first(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    ask(cli, agent)
    until(lambda: daemon.fakes.speech_out.spoken)
    assert daemon.fakes.speech_out.texts == ["travel asks: Which hotel?"]


def fast(cli: CliRunner, *, answer: float = 0.5, nobody: float = 0.0) -> None:
    ok(cli, "config", "set", "questions.answer_silence_seconds", str(answer))
    ok(cli, "config", "set", "questions.open_mic_silence_seconds", str(nobody))


def hear(daemon: DaemonThread, *chunks: bytes, then: str = "") -> None:
    daemon.fakes.audio_in.chunks = list(chunks)
    daemon.fakes.speech_to_text.text = then


def test_an_open_mic_question_is_answered_by_voice_to_the_asking_agent(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    fast(cli)
    hear(daemon, SPEECH, SPEECH, QUIET, then="the harbour one")
    question = ask(cli, agent, "--open-mic")
    until(lambda: ok(cli, "status")["pending_questions"] == 0)
    [message] = ok(cli, "inbox", "--agent", agent)["messages"]
    assert (message["kind"], message["text"], message["question_id"]) == (
        "answer",
        "the harbour one",
        question,
    )
    assert daemon.fakes.paste.pasted == []
    assert daemon.fakes.display.indicator_live is False


def test_the_mic_stays_shut_without_open_mic_flag_or_with_the_setting_off(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    ask(cli, agent)
    until(lambda: daemon.fakes.speech_out.spoken)
    ok(cli, "config", "set", "questions.open_mic", "false")
    ask(cli, agent, "--open-mic")
    until(lambda: len(daemon.fakes.speech_out.spoken) == 2)
    time.sleep(0.2)
    assert daemon.fakes.audio_in.recording is False
    assert daemon.fakes.display.cues == []


def test_the_mic_opens_only_after_the_question_has_been_spoken(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    fast(cli)
    daemon.fakes.speech_out.hold = True
    ask(cli, agent, "--open-mic")
    until(lambda: daemon.fakes.speech_out.spoken)
    time.sleep(0.2)
    assert daemon.fakes.audio_in.recording is False
    daemon.fakes.speech_out.release()
    until(lambda: daemon.fakes.audio_in.recording)


def test_nobody_speaking_closes_the_mic_and_the_question_stays_pending(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    fast(cli, nobody=0.3)
    hear(daemon, QUIET, QUIET)
    ask(cli, agent, "--open-mic")
    until(lambda: daemon.fakes.audio_in.recording)
    until(lambda: not daemon.fakes.audio_in.recording)
    assert ok(cli, "status")["pending_questions"] == 1
    assert ok(cli, "inbox", "--agent", agent)["messages"] == []


def test_a_zero_silence_setting_keeps_the_mic_open_until_someone_speaks(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    fast(cli, nobody=0)
    ask(cli, agent, "--open-mic")
    until(lambda: daemon.fakes.audio_in.recording)
    time.sleep(0.5)
    assert daemon.fakes.audio_in.recording is True


def test_an_answer_of_nothing_leaves_the_question_pending(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    fast(cli)
    hear(daemon, SPEECH, QUIET, then="")
    daemon.fakes.voice_detector.silent = False
    ask(cli, agent, "--open-mic")
    until(lambda: any("heard nothing" in n for n in daemon.fakes.display.notices))
    assert ok(cli, "status")["pending_questions"] == 1


def test_a_key_press_cuts_a_voice_reply_off_at_once_and_starts_listening(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    daemon.fakes.speech_out.hold = True
    ok(cli, "say", "--agent", agent, "tests pass")
    until(lambda: daemon.fakes.speech_out.spoken)
    daemon.fakes.hotkeys.press("right_command")
    until(lambda: daemon.fakes.speech_out.stops)
    until(lambda: daemon.fakes.audio_in.recording)
    assert daemon.fakes.speech_out.texts == ["travel here: tests pass"]  # not replayed


def test_a_cut_off_question_stays_pending_and_opens_no_mic_by_itself(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    daemon.fakes.speech_out.hold = True
    ask(cli, agent, "--open-mic")
    until(lambda: daemon.fakes.speech_out.spoken)
    daemon.fakes.hotkeys.press("right_option")
    until(lambda: daemon.fakes.speech_out.stops)
    until(lambda: daemon.fakes.audio_in.recording)
    daemon.fakes.hotkeys.release("right_option")
    until(lambda: not daemon.fakes.audio_in.recording)
    assert ok(cli, "status")["pending_questions"] == 1
    assert daemon.fakes.speech_out.texts == ["travel asks: Which hotel?"]  # once


def test_a_key_press_while_the_mic_listens_for_an_answer_takes_the_mic(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    fast(cli)
    hear(daemon, SPEECH)
    ask(cli, agent, "--open-mic")
    until(lambda: daemon.fakes.audio_in.recording)
    daemon.fakes.hotkeys.press("right_option")
    until(lambda: daemon.daemon.dictation_id)
    time.sleep(
        0.3
    )  # the interrupted listener must neither answer nor end the dictation
    assert daemon.daemon.dictation_id
    assert ok(cli, "status")["pending_questions"] == 1
    daemon.fakes.hotkeys.release("right_option")


def test_a_muted_question_is_still_shown_but_not_spoken(
    cli: CliRunner, daemon: DaemonThread, agent: str
) -> None:
    ok(cli, "mute")
    question = ask(cli, agent, "--open-mic")
    time.sleep(0.2)
    assert daemon.fakes.speech_out.spoken == []
    assert daemon.fakes.audio_in.recording is False
    [(title, body)] = daemon.fakes.display.notifications
    assert title == "travel asks"
    assert "Which hotel?" in body
    assert ok(cli, "status")["questions"][0]["id"] == question
