import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.cli import app


def run(cli: CliRunner, *args: str) -> tuple[int, dict[str, Any]]:
    result = cli.invoke(app, [*args, "--json"])
    return result.exit_code, json.loads(result.output)


def ok(cli: CliRunner, *args: str) -> dict[str, Any]:
    code, reply = run(cli, *args)
    assert code == 0, reply
    return reply


def wait_for(condition: Callable[[], object]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


@pytest.fixture
def agent(cli: CliRunner, daemon: DaemonThread) -> str:
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    return str(ok(cli, "agent", "register", "--folder", "/work/travel")["agent_id"])


def ask(cli: CliRunner, agent: str, text: str = "Which hotel?", *more: str) -> str:
    return str(ok(cli, "ask", text, "--agent", agent, *more)["question_id"])


def answer_with_keys(fakes: FakeEngine, said: str) -> None:
    fakes.speech_to_text.text = said
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    fakes.hotkeys.press("right_option")
    wait_for(lambda: fakes.audio_in.recording)
    fakes.hotkeys.release("right_option")
    fakes.hotkeys.release("right_command")


def test_ask_returns_a_question_id_and_status_lists_it(
    cli: CliRunner, agent: str
) -> None:
    question = ask(cli, agent)
    status = ok(cli, "status")
    assert status["pending_questions"] == 1
    [listed] = status["questions"]
    assert (listed["id"], listed["agent"], listed["text"]) == (
        question,
        "travel",
        "Which hotel?",
    )


def test_both_agent_keys_deliver_the_dictation_as_an_answer(
    cli: CliRunner, agent: str, fakes: FakeEngine
) -> None:
    question = ask(cli, agent)
    answer_with_keys(fakes, "the harbour one")
    wait_for(lambda: ok(cli, "status")["pending_questions"] == 0)
    [message] = ok(cli, "inbox", "--agent", agent)["messages"]
    assert (message["kind"], message["text"], message["question_id"]) == (
        "answer",
        "the harbour one",
        question,
    )
    assert fakes.paste.pasted == []


def test_questions_queue_oldest_first(
    cli: CliRunner, agent: str, fakes: FakeEngine
) -> None:
    first = ask(cli, agent, "First?")
    second = ask(cli, agent, "Second?")
    answer_with_keys(fakes, "one")
    wait_for(lambda: ok(cli, "status")["pending_questions"] == 1)
    assert ok(cli, "status")["questions"][0]["id"] == second
    assert ok(cli, "inbox", "--agent", agent)["messages"][0]["question_id"] == first


def test_nothing_heard_leaves_the_question_pending(
    cli: CliRunner, agent: str, fakes: FakeEngine
) -> None:
    ask(cli, agent)
    answer_with_keys(fakes, "")
    wait_for(lambda: any("heard nothing" in n for n in fakes.display.notices))
    assert ok(cli, "status")["pending_questions"] == 1


def test_agent_keys_with_no_question_send_the_words_to_the_only_agent(
    cli: CliRunner, agent: str, fakes: FakeEngine
) -> None:
    answer_with_keys(fakes, "hello")
    wait_for(lambda: ok(cli, "inbox", "--agent", agent, "--all")["messages"])
    [message] = ok(cli, "inbox", "--agent", agent, "--all")["messages"]
    assert (message["kind"], message["text"]) == ("message", "hello")
    assert fakes.paste.pasted == []


def test_cancel_withdraws_a_question_and_unknown_ids_are_refused(
    cli: CliRunner, agent: str
) -> None:
    question = ask(cli, agent)
    ok(cli, "cancel", question)
    assert ok(cli, "status")["pending_questions"] == 0
    code, reply = run(cli, "cancel", question)
    assert code != 0
    assert reply["error"]["kind"] == "unknown_question"
    assert run(cli, "cancel", "nope")[1]["error"]["kind"] == "unknown_question"


def test_ask_needs_a_known_agent_and_allowed_agents(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    assert run(cli, "ask", "Hi?", "--agent", "x")[1]["error"]["kind"] == (
        "agents_not_allowed"
    )
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    assert run(cli, "ask", "Hi?", "--agent", "x")[1]["error"]["kind"] == (
        "unknown_agent"
    )


def test_questions_survive_a_daemon_restart(
    cli: CliRunner, vox_home: Path, fakes: FakeEngine
) -> None:
    first = DaemonThread(vox_home, fakes)
    first.start()
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    agent = ok(cli, "agent", "register", "--folder", "/w/travel", "--session", "s")[
        "agent_id"
    ]
    question = ask(cli, agent)
    first.stop()
    second = DaemonThread(vox_home, fakes)
    second.start()
    try:
        assert ok(cli, "status")["questions"][0]["id"] == question
        answer_with_keys(fakes, "yes")
        wait_for(lambda: ok(cli, "inbox", "--agent", agent)["messages"])
    finally:
        second.stop()


def test_an_unanswered_question_expires_after_its_timeout_only(
    cli: CliRunner, agent: str, fakes: FakeEngine
) -> None:
    patient = ask(cli, agent, "Patient?")
    hasty = ask(cli, agent, "Hasty?", "--timeout", "30")
    fakes.clock.advance(29)
    assert ok(cli, "status")["pending_questions"] == 2
    fakes.clock.advance(2)
    assert [q["id"] for q in ok(cli, "status")["questions"]] == [patient]
    [message] = ok(cli, "inbox", "--agent", agent)["messages"]
    assert (message["kind"], message["question_id"]) == ("expired", hasty)


def test_the_questions_setting_gives_a_default_timeout(
    cli: CliRunner, agent: str, fakes: FakeEngine
) -> None:
    ok(cli, "config", "set", "questions.timeout_seconds", "10")
    ask(cli, agent)
    fakes.clock.advance(11)
    assert ok(cli, "status")["pending_questions"] == 0


def test_a_notification_shows_each_question_and_the_keys_that_answer_it(
    cli: CliRunner, agent: str, fakes: FakeEngine
) -> None:
    ask(cli, agent, "Which hotel?")
    [(title, text)] = fakes.display.notifications
    assert "travel" in title
    assert "Which hotel?" in text
    assert "right command + right option" in text
