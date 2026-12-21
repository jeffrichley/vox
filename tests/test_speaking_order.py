"""Who speaks first when several agents are waiting, and who answers aloud."""

import json
import time
from collections.abc import Callable
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread
from tests.test_routing_keys import hold
from vox.cli import app
from vox.engine import Focus
from vox.speaker import Utterance


def ok(cli: CliRunner, *args: str) -> dict[str, Any]:
    result = cli.invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    parsed: dict[str, Any] = json.loads(result.output)
    return parsed


def until(condition: Callable[[], object]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


@pytest.fixture
def agents(cli: CliRunner, daemon: DaemonThread) -> dict[str, str]:
    """Agents `travel`, `pooka` and `docs`, with agents allowed."""
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    return {
        name: str(
            ok(cli, "agent", "register", "--folder", f"/w/{name}", "--tty", tty)[
                "agent_id"
            ]
        )
        for name, tty in [("travel", "ttys1"), ("pooka", "ttys2"), ("docs", "ttys3")]
    }


def say(cli: CliRunner, agent: str, text: str) -> None:
    ok(cli, "say", "--agent", agent, text)


def spoken_order(
    cli: CliRunner,
    daemon: DaemonThread,
    agents: dict[str, str],
    waiting: list[str],
    *,
    questions: tuple[str, ...] = (),
) -> list[str]:
    """Queue replies while the first plays, release, return what was said after it."""
    speech = daemon.fakes.speech_out
    speech.hold = True
    say(cli, agents["docs"], "first")
    until(lambda: speech.spoken)
    for name in waiting:
        say(cli, agents[name], f"{name} update")
    for name in questions:
        text = f"{name} asks"
        question = Utterance(name, agents[name], text, "question")
        daemon.daemon.submit(_enqueue(daemon, question)).result(timeout=5)
    until(lambda: len(daemon.daemon.speaker.waiting) == len(waiting) + len(questions))
    speech.release()
    until(lambda: len(speech.spoken) == 1 + len(waiting) + len(questions))
    return speech.texts[1:]


async def _enqueue(daemon: DaemonThread, utterance: Utterance) -> None:
    daemon.daemon.speaker.enqueue(utterance)


def test_by_default_the_oldest_goes_first_when_nobody_is_in_focus(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    heard = spoken_order(cli, daemon, agents, ["travel", "pooka"])
    assert heard == ["travel here: travel update", "pooka here: pooka update"]


def test_the_agent_in_focus_goes_before_older_ones(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    daemon.fakes.terminal.focus = Focus("fake", tty="ttys2")
    heard = spoken_order(cli, daemon, agents, ["travel", "pooka"])
    assert heard == ["pooka here: pooka update", "travel here: travel update"]


def test_questions_go_before_the_agent_in_focus(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    daemon.fakes.terminal.focus = Focus("fake", tty="ttys2")
    heard = spoken_order(cli, daemon, agents, ["travel", "pooka"], questions=("docs",))
    assert heard[0] == "docs asks"
    assert heard[1:] == ["pooka here: pooka update", "travel here: travel update"]


def test_the_order_is_a_setting(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    ok(cli, "config", "set", "speaking.order", '["oldest"]')
    daemon.fakes.terminal.focus = Focus("fake", tty="ttys2")
    heard = spoken_order(cli, daemon, agents, ["travel", "pooka"])
    assert heard == ["travel here: travel update", "pooka here: pooka update"]


def test_a_rule_left_out_of_the_order_still_ends_with_the_oldest(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    ok(cli, "config", "set", "speaking.order", '["focused"]')
    daemon.fakes.terminal.focus = Focus("fake", tty="ttys3")
    heard = spoken_order(cli, daemon, agents, ["travel", "pooka"])
    assert heard == ["travel here: travel update", "pooka here: pooka update"]


def test_a_terminal_that_fails_leaves_the_oldest_first(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    daemon.fakes.terminal.crash = True
    heard = spoken_order(cli, daemon, agents, ["travel", "pooka"])
    assert heard == ["travel here: travel update", "pooka here: pooka update"]


def test_speaking_shows_the_name_and_notes_who_spoke_for_routing(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    daemon.fakes.speech_out.hold = True
    say(cli, agents["pooka"], "done")
    until(lambda: daemon.fakes.speech_out.spoken)
    assert "pooka: update" in daemon.fakes.display.notices
    # speaking: the routing window is open however much time passes
    daemon.fakes.clock.advance(100)
    assert daemon.daemon.router.look().spoke is not None
    assert daemon.daemon.router.look().spoke.agent_id == agents["pooka"]  # type: ignore[union-attr]
    daemon.fakes.speech_out.release()
    until(lambda: daemon.daemon.speaker.speaking is None)
    until(lambda: daemon.daemon.router.look().spoke.seconds_ago < 1)  # type: ignore[union-attr]


def _heard(cli: CliRunner, agent: str) -> list[dict[str, Any]]:
    return list(ok(cli, "inbox", "--agent", agent, "--all")["messages"])


def test_an_agent_out_of_focus_is_asked_to_answer_aloud(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    daemon.fakes.terminal.focus = Focus("fake", tty="ttys1")
    hold(daemon.fakes, "docs", number="3")
    until(lambda: _heard(cli, agents["docs"]))
    [message] = _heard(cli, agents["docs"])
    assert message["reply_aloud"] is True


def test_the_agent_in_focus_is_not(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    daemon.fakes.terminal.focus = Focus("fake", tty="ttys1")
    hold(daemon.fakes, "hello")
    until(lambda: _heard(cli, agents["travel"]))
    assert _heard(cli, agents["travel"])[0]["reply_aloud"] is False


def test_the_setting_turns_answering_aloud_off(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    ok(cli, "config", "set", "speaking.unfocused_answer_aloud", "false")
    hold(daemon.fakes, "hello", number="2")
    until(lambda: _heard(cli, agents["pooka"]))
    assert _heard(cli, agents["pooka"])[0]["reply_aloud"] is False


def test_muted_speech_never_asks_for_an_answer_aloud(
    cli: CliRunner, daemon: DaemonThread, agents: dict[str, str]
) -> None:
    ok(cli, "mute")
    hold(daemon.fakes, "hello", number="2")
    until(lambda: _heard(cli, agents["pooka"]))
    assert _heard(cli, agents["pooka"])[0]["reply_aloud"] is False


def test_the_claude_code_hook_tells_claude_to_answer_aloud() -> None:
    from vox.adapters.claude_code import RULES, format_messages

    lines = format_messages(
        [{"kind": "message", "text": "status?", "reply_aloud": True}]
    )
    assert "status?" in lines
    assert "vox say" in lines
    assert "vox say" not in format_messages([{"kind": "message", "text": "status?"}])
    assert "not looking at this session" in RULES


def test_other_harnesses_get_the_same_instruction() -> None:
    from datetime import UTC, datetime

    from vox.protocol import ANSWER_ALOUD, InboxMessage

    now = datetime.now(UTC)
    quiet = InboxMessage(id="a", kind="message", text="hi", time=now)
    loud = InboxMessage(id="b", kind="message", text="hi", time=now, reply_aloud=True)
    assert quiet.heard == "hi"
    assert loud.heard == f"hi {ANSWER_ALOUD}"
