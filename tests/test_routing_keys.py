"""The agent keys, routed: who a Dictation reaches, driven through the Daemon."""

import json
import os
import time
from collections.abc import Callable
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.cli import app
from vox.engine import Focus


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
def allowed(cli: CliRunner, daemon: DaemonThread) -> None:
    ok(cli, "config", "set", "daemon.agents_allowed", "true")


def register(cli: CliRunner, folder: str, *more: str) -> str:
    return str(ok(cli, "agent", "register", "--folder", folder, *more)["agent_id"])


def hold(fakes: FakeEngine, said: str, *, number: str | None = None) -> None:
    """Hold both agent keys (and a number key), say `said`, let go."""
    fakes.speech_to_text.text = said
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    fakes.hotkeys.press("right_option")
    wait_for(lambda: fakes.display.labels)
    if number:
        fakes.hotkeys.press(number)
        fakes.hotkeys.release(number)
    fakes.hotkeys.release("right_option")
    fakes.hotkeys.release("right_command")
    wait_for(lambda: not fakes.audio_in.recording)
    settled(fakes)


def settled(fakes: FakeEngine) -> None:
    """Wait until the Daemon has stopped showing things for a moment."""
    seen, since = None, time.monotonic()
    while time.monotonic() - since < 0.15:
        now = (len(fakes.display.labels), len(fakes.display.notices))
        if now != seen:
            seen, since = now, time.monotonic()
        time.sleep(0.01)


def texts(cli: CliRunner, agent: str) -> list[str]:
    return [m["text"] for m in ok(cli, "inbox", "--agent", agent, "--all")["messages"]]


def settle(cli: CliRunner, agent: str) -> list[str]:
    wait_for(lambda: texts(cli, agent))
    return texts(cli, agent)


def quiet(cli: CliRunner, fakes: FakeEngine, *agents: str) -> None:
    """Check nobody in `agents` got words."""
    settled(fakes)
    assert all(texts(cli, a) == [] for a in agents)


def test_the_agent_in_focus_gets_the_words_found_by_its_tty(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    pooka = register(cli, "/w/pooka", "--tty", "ttys004")
    fakes.terminal.focus = Focus("fake", pane_id="p1", tty="/dev/ttys004")
    hold(fakes, "run the tests")
    assert settle(cli, pooka) == ["run the tests"]
    assert texts(cli, travel) == []


def test_the_agent_in_focus_is_found_by_the_pane_in_its_terminal_env(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--env", "HC_TERMINAL_ID=w1-p1")
    pooka = register(cli, "/w/pooka", "--env", "HC_TERMINAL_ID=w1-p2")
    fakes.terminal.focus = Focus("fake", pane_id="w1-p1")
    hold(fakes, "hello")
    assert settle(cli, travel) == ["hello"]
    assert texts(cli, pooka) == []


def test_the_generic_fallback_finds_the_one_agent_under_the_front_app(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    fakes.processes.parents[os.getpid()] = [500, 77]
    travel = register(cli, "/w/travel")
    fakes.processes.parents[os.getpid()] = [600, 88]
    pooka = register(cli, "/w/pooka")
    fakes.terminal.focus = Focus("app", pid=77)
    hold(fakes, "hello")
    assert settle(cli, travel) == ["hello"]
    assert texts(cli, pooka) == []


def test_two_agents_under_the_front_app_fall_back_to_the_other_rules(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    fakes.processes.parents[os.getpid()] = [77]
    travel = register(cli, "/w/travel")
    pooka = register(cli, "/w/pooka")
    fakes.terminal.focus = Focus("app", pid=77)
    hold(fakes, "hello")
    quiet(cli, fakes, travel, pooka)
    label, detail = fakes.display.labels[-1]
    assert label is None or "who?" in label
    assert detail is None or "1 travel" in detail


def test_the_focus_is_read_when_the_keys_go_down_not_when_they_come_up(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    pooka = register(cli, "/w/pooka", "--tty", "ttys004")
    fakes.terminal.focus = Focus("fake", tty="ttys003")
    fakes.speech_to_text.text = "hello"
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    fakes.hotkeys.press("right_option")
    wait_for(lambda: fakes.display.labels)
    fakes.terminal.focus = Focus("fake", tty="ttys004")  # the person looks away
    fakes.hotkeys.release("right_option")
    fakes.hotkeys.release("right_command")
    assert settle(cli, travel) == ["hello"]
    assert texts(cli, pooka) == []
    assert fakes.terminal.asked == 1


def test_a_terminal_that_fails_or_is_switched_off_leaves_the_other_rules(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    register(cli, "/w/pooka", "--tty", "ttys004")
    fakes.terminal.focus = Focus("fake", tty="ttys003")
    ok(cli, "config", "set", "adapters.fake-terminal", "false")
    hold(fakes, "hello")
    quiet(cli, fakes, travel)
    assert fakes.terminal.asked == 0
    ok(cli, "config", "set", "adapters.fake-terminal", "true")
    fakes.terminal.crash = True
    fakes.display.notices.clear()
    hold(fakes, "hello again")
    quiet(cli, fakes, travel)


def test_the_first_terminal_that_knows_decides_even_when_it_finds_no_agent(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    register(cli, "/w/pooka", "--tty", "ttys004")
    fakes.terminal.focus = Focus("fake", tty="ttys999")  # a pane with no agent
    hold(fakes, "hello")
    quiet(cli, fakes, travel)


def test_a_number_pressed_beats_a_name_and_the_focus(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    pooka = register(cli, "/w/pooka", "--tty", "ttys004")
    fakes.terminal.focus = Focus("fake", tty="ttys003")
    hold(fakes, "travel, hello", number="2")
    assert settle(cli, pooka) == ["travel, hello"]
    assert texts(cli, travel) == []


def test_a_name_said_first_beats_the_focus_and_is_cut_from_the_words(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    pooka = register(cli, "/w/pooka", "--tty", "ttys004")
    fakes.terminal.focus = Focus("fake", tty="ttys003")
    hold(fakes, "Puka, run the tests.")
    assert settle(cli, pooka) == ["Run the tests."]
    assert texts(cli, travel) == []


def test_vox_stop_reaches_vox_and_not_vox_2(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    first = register(cli, "/w/vox")
    second = register(cli, "/w/vox")
    assert ok(cli, "agent", "rename", "vox 2", "--agent", second)["name"] == "vox 2"
    hold(fakes, "Vox, stop.")
    assert settle(cli, first) == ["Stop."]
    assert texts(cli, second) == []


def test_the_agent_in_focus_with_a_question_gets_the_words_as_the_answer(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    pooka = register(cli, "/w/pooka", "--tty", "ttys004")
    asked = ok(cli, "ask", "Which hotel?", "--agent", pooka)["question_id"]
    fakes.terminal.focus = Focus("fake", tty="ttys004")
    hold(fakes, "the harbour one")
    wait_for(lambda: ok(cli, "status")["pending_questions"] == 0)
    [message] = ok(cli, "inbox", "--agent", pooka)["messages"]
    assert (message["kind"], message["question_id"]) == ("answer", asked)
    assert texts(cli, travel) == []


def test_with_no_focus_the_agent_that_just_spoke_gets_the_words_for_a_window(
    cli: CliRunner, allowed: None, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel")
    register(cli, "/w/pooka")
    daemon.daemon.note_spoke(travel, "question")
    fakes.clock.advance(30)
    hold(fakes, "yes")
    assert settle(cli, travel) == ["yes"]
    daemon.daemon.note_spoke(travel, "update")
    fakes.clock.advance(9)
    hold(fakes, "no")
    quiet(cli, fakes)
    assert texts(cli, travel) == ["yes"]


def test_an_agent_still_speaking_counts_as_just_spoke(
    cli: CliRunner, allowed: None, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    register(cli, "/w/travel")
    pooka = register(cli, "/w/pooka")
    daemon.daemon.note_spoke(pooka, "update", speaking=True)
    fakes.clock.advance(100)
    hold(fakes, "hello")
    assert settle(cli, pooka) == ["hello"]


def test_with_no_focus_the_only_agent_asking_gets_the_answer(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    register(cli, "/w/travel")
    pooka = register(cli, "/w/pooka")
    ok(cli, "ask", "Ship it?", "--agent", pooka)
    hold(fakes, "yes")
    wait_for(lambda: ok(cli, "status")["pending_questions"] == 0)
    assert ok(cli, "inbox", "--agent", pooka)["messages"][0]["text"] == "yes"


def test_the_only_agent_running_gets_the_words_and_a_closed_one_does_not_count(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel")
    pooka = register(cli, "/w/pooka")
    ok(cli, "agent", "unregister", travel)
    hold(fakes, "hello")
    assert settle(cli, pooka) == ["hello"]


def test_when_no_rule_decides_vox_keeps_the_words_and_a_number_sends_them(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel")
    pooka = register(cli, "/w/pooka")
    hold(fakes, "do the thing")
    quiet(cli, fakes, travel, pooka)
    assert "who?" in str(fakes.display.labels[-1][0])
    fakes.display.labels.clear()
    hold(fakes, "", number="2")
    assert settle(cli, pooka) == ["do the thing"]
    assert texts(cli, travel) == []


def test_a_name_alone_sends_the_kept_words_to_that_agent(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel")
    register(cli, "/w/pooka")
    hold(fakes, "do the thing")
    quiet(cli, fakes)
    hold(fakes, "travel")
    assert settle(cli, travel) == ["do the thing"]


def test_kept_words_are_let_go_after_the_window(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel")
    pooka = register(cli, "/w/pooka")
    hold(fakes, "do the thing")
    quiet(cli, fakes)
    fakes.clock.advance(11)
    hold(fakes, "", number="2")
    quiet(cli, fakes, travel, pooka)


def test_a_longer_window_keeps_the_words_longer(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    register(cli, "/w/travel")
    pooka = register(cli, "/w/pooka")
    ok(cli, "config", "set", "routing.unsent_seconds", "60")
    hold(fakes, "do the thing")
    quiet(cli, fakes)
    fakes.clock.advance(50)
    hold(fakes, "", number="2")
    assert settle(cli, pooka) == ["do the thing"]


def test_unsure_can_be_set_to_use_the_last_agent_talked_to(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    register(cli, "/w/travel")
    pooka = register(cli, "/w/pooka")
    hold(fakes, "pooka, first")
    assert settle(cli, pooka) == ["First"]
    ok(cli, "config", "set", "routing.unsure", "last")
    hold(fakes, "second")
    wait_for(lambda: len(texts(cli, pooka)) == 2)


def test_a_rule_switched_off_in_settings_is_not_used(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    register(cli, "/w/pooka", "--tty", "ttys004")
    fakes.terminal.focus = Focus("fake", tty="ttys003")
    ok(cli, "config", "set", "routing.use_focus", "false")
    hold(fakes, "hello")
    quiet(cli, fakes, travel)


def test_the_focus_can_be_set_to_beat_a_spoken_name(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    travel = register(cli, "/w/travel", "--tty", "ttys003")
    pooka = register(cli, "/w/pooka", "--tty", "ttys004")
    fakes.terminal.focus = Focus("fake", tty="ttys003")
    ok(cli, "config", "set", "routing.spoken_name_beats_focus", "false")
    hold(fakes, "pooka, hello")
    assert settle(cli, travel) == ["pooka, hello"]
    assert texts(cli, pooka) == []


def test_the_label_shows_the_target_and_every_agents_number_and_name_while_held(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    register(cli, "/w/travel", "--tty", "ttys003")
    pooka = register(cli, "/w/pooka", "--tty", "ttys004")
    ask = ok(cli, "ask", "Which hotel?", "--agent", pooka)["question_id"]
    assert ask
    fakes.terminal.focus = Focus("fake", tty="ttys004")
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    fakes.hotkeys.press("right_option")
    wait_for(lambda: fakes.display.labels)
    text, detail = fakes.display.labels[-1]
    assert text is not None
    assert "pooka" in text
    assert detail is not None
    assert "1 travel" in detail
    assert "2 pooka" in detail
    assert "Which hotel?" in detail
    fakes.hotkeys.press("1")
    wait_for(lambda: "travel" in str(fakes.display.labels[-1][0]))
    fakes.hotkeys.release("1")
    fakes.hotkeys.release("right_option")
    fakes.hotkeys.release("right_command")
    wait_for(lambda: fakes.display.labels[-1] == (None, None))


def test_agent_keys_with_no_agent_running_say_so(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    fakes.hotkeys.press("right_option")
    wait_for(lambda: fakes.display.labels)
    assert "no agent" in str(fakes.display.labels[-1][0])


def test_a_number_no_agent_has_is_refused_on_screen(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    register(cli, "/w/travel")
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    fakes.hotkeys.press("right_option")
    wait_for(lambda: fakes.display.labels)
    fakes.hotkeys.press("7")
    wait_for(lambda: any("7" in n for n in fakes.display.notices))


def test_number_keys_can_be_switched_off(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    register(cli, "/w/travel")
    ok(cli, "config", "set", "keys.number_keys", "false")
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    fakes.hotkeys.press("right_option")
    wait_for(lambda: fakes.display.labels)
    fakes.hotkeys.press("1")
    wait_for(lambda: not fakes.audio_in.recording)


def test_an_agent_renames_itself_when_told_and_is_then_reached_by_the_new_name(
    cli: CliRunner, allowed: None, fakes: FakeEngine
) -> None:
    first = register(cli, "/w/work")
    second = register(cli, "/w/work")
    assert ok(cli, "agent", "rename", "docs", "--agent", second)["name"] == "docs"
    assert ok(cli, "agent", "rename", "docs", "--agent", first)["name"] == "docs 2", (
        "a name another agent has gets a number"
    )
    assert any("now called" in n for n in fakes.display.notices)
    hold(fakes, "Docs, update the readme.")
    assert settle(cli, second) == ["Update the readme."]
    assert texts(cli, first) == []


def test_a_rename_needs_allowed_agents_a_known_agent_and_a_name(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    assert run(cli, "agent", "rename", "x", "--agent", "a")[1]["error"]["kind"] == (
        "agents_not_allowed"
    )
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    assert run(cli, "agent", "rename", "x", "--agent", "a")[1]["error"]["kind"] == (
        "unknown_agent"
    )
    agent = register(cli, "/w/travel")
    assert run(cli, "agent", "rename", "", "--agent", agent)[1]["error"]["kind"] == (
        "invalid_request"
    )


def test_registering_remembers_the_process_chain_across_a_restart(
    cli: CliRunner, vox_home: Any, fakes: FakeEngine
) -> None:
    first = DaemonThread(vox_home, fakes)
    first.start()
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    fakes.processes.parents[os.getpid()] = [77]
    agent = ok(cli, "agent", "register", "--folder", "/w/t", "--session", "s")[
        "agent_id"
    ]
    first.stop()
    second = DaemonThread(vox_home, fakes)
    second.start()
    try:
        fakes.terminal.focus = Focus("app", pid=77)
        hold(fakes, "hello")
        assert settle(cli, agent) == ["hello"]
    finally:
        second.stop()
