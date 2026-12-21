import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox import client
from vox.cli import app
from vox.protocol import ProtocolError


def run(cli: CliRunner, *args: str) -> tuple[int, dict[str, Any]]:
    result = cli.invoke(app, [*args, "--json"])
    return result.exit_code, json.loads(result.output)


def ok(cli: CliRunner, *args: str) -> dict[str, Any]:
    code, reply = run(cli, *args)
    assert code == 0, reply
    return reply


def error_kind(cli: CliRunner, *args: str) -> str:
    code, reply = run(cli, *args)
    assert code != 0
    return str(reply["error"]["kind"])


@pytest.fixture
def allowed(cli: CliRunner, daemon: DaemonThread) -> None:
    ok(cli, "config", "set", "daemon.agents_allowed", "true")


def register(cli: CliRunner, folder: str = "/work/vox", *more: str) -> dict[str, Any]:
    return ok(cli, "agent", "register", "--folder", folder, *more)


# --- access ---------------------------------------------------------------------


def test_agent_calls_fail_until_the_person_allows_agents(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    assert error_kind(cli, "agent", "register") == "agents_not_allowed"
    assert error_kind(cli, "inbox", "--agent", "x") == "agents_not_allowed"
    assert error_kind(cli, "agent", "unregister", "x") == "agents_not_allowed"
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    assert register(cli)["ok"]


@pytest.mark.usefixtures("allowed")
def test_the_person_can_withdraw_access(cli: CliRunner) -> None:
    ok(cli, "config", "set", "daemon.agents_allowed", "false")
    assert error_kind(cli, "agent", "register") == "agents_not_allowed"


# --- registering and names ------------------------------------------------------


@pytest.mark.usefixtures("allowed")
def test_register_returns_an_agent_id_and_a_resumed_session_keeps_it(
    cli: CliRunner,
) -> None:
    first = register(cli, "/work/vox", "--session", "s1")
    assert first["agent_id"]
    assert first["resumed"] is False
    again = register(cli, "/work/vox", "--session", "s1")
    assert again["agent_id"] == first["agent_id"]
    assert again["resumed"] is True
    assert again["name"] == first["name"]


@pytest.mark.usefixtures("allowed")
def test_names_are_the_repo_then_a_number(cli: CliRunner) -> None:
    names = [register(cli, "/work/vox")["name"] for _ in range(3)]
    assert names == ["vox", "vox 2", "vox 3"]
    assert register(cli, "/work/travel")["name"] == "travel"


@pytest.mark.usefixtures("allowed")
def test_two_sessions_registering_at_once_get_different_names() -> None:
    names: list[str] = []

    def go(session: str) -> None:
        reply = client.call("register", {"folder": "/work/vox", "session": session})
        names.append(reply["name"])

    threads = [threading.Thread(target=go, args=(f"s{i}",)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(names)) == 8
    assert "vox" in names


@pytest.mark.usefixtures("allowed")
def test_register_without_a_folder_still_names_the_agent(cli: CliRunner) -> None:
    assert ok(cli, "agent", "register", "--folder", "")["name"]


# --- reading the Inbox ----------------------------------------------------------


@pytest.mark.usefixtures("allowed")
def test_inbox_returns_messages_once_and_all_rereads_them(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    agent = register(cli)["agent_id"]
    daemon.post(agent, "turn it off", kind="message")
    daemon.post(agent, "blue", kind="answer", question_id="q1")
    first = ok(cli, "inbox", "--agent", agent)["messages"]
    assert [m["kind"] for m in first] == ["message", "answer"]
    assert first[1]["question_id"] == "q1"
    assert first[0]["text"] == "turn it off"
    assert first[0]["id"]
    assert first[0]["time"].startswith("2026-01-01T12:00")
    assert ok(cli, "inbox", "--agent", agent)["messages"] == []
    again = ok(cli, "inbox", "--agent", agent, "--all")["messages"]
    assert [m["id"] for m in again] == [m["id"] for m in first]


@pytest.mark.usefixtures("allowed")
def test_an_expired_question_arrives_as_an_expired_message(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    agent = register(cli)["agent_id"]
    daemon.post(agent, "", kind="expired", question_id="q9")
    [message] = ok(cli, "inbox", "--agent", agent)["messages"]
    assert (message["kind"], message["question_id"]) == ("expired", "q9")


@pytest.mark.usefixtures("allowed")
def test_an_agent_reads_only_its_own_messages(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    mine, other = register(cli)["agent_id"], register(cli)["agent_id"]
    daemon.post(other, "not for you")
    assert ok(cli, "inbox", "--agent", mine, "--all")["messages"] == []
    assert len(ok(cli, "inbox", "--agent", other)["messages"]) == 1


@pytest.mark.usefixtures("allowed")
def test_inbox_for_an_unknown_agent_is_refused(cli: CliRunner) -> None:
    assert error_kind(cli, "inbox", "--agent", "nope") == "unknown_agent"
    assert error_kind(cli, "agent", "unregister", "nope") == "unknown_agent"


@pytest.mark.usefixtures("allowed")
def test_malformed_requests_are_invalid_request() -> None:
    for op, args in [
        ("inbox", {}),
        ("inbox", {"agent": "x", "timeout": "soon"}),
        ("inbox", {"agent": "x", "timeout": -1}),
        ("inbox", {"agent": "x", "bogus": 1}),
        ("register", {"folder": 7}),
    ]:
        with pytest.raises(ProtocolError) as caught:
            client.call(op, args)
        assert caught.value.kind == "invalid_request", (op, args)


# --- waiting --------------------------------------------------------------------


@pytest.mark.usefixtures("allowed")
def test_wait_returns_an_empty_list_after_the_timeout(cli: CliRunner) -> None:
    agent = register(cli)["agent_id"]
    reply = ok(cli, "inbox", "--agent", agent, "--wait", "--timeout", "0.1")
    assert reply["messages"] == []


@pytest.mark.usefixtures("allowed")
def test_wait_returns_as_soon_as_a_message_arrives(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    agent = register(cli)["agent_id"]
    timer = threading.Timer(0.2, daemon.post, args=(agent, "hello"))
    timer.start()
    reply = ok(cli, "inbox", "--agent", agent, "--wait", "--timeout", "20")
    timer.join()
    assert [m["text"] for m in reply["messages"]] == ["hello"]


@pytest.mark.usefixtures("allowed")
def test_wait_with_a_message_already_there_returns_at_once(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    agent = register(cli)["agent_id"]
    daemon.post(agent, "already")
    reply = ok(cli, "inbox", "--agent", agent, "--wait", "--timeout", "20")
    assert len(reply["messages"]) == 1


@pytest.mark.usefixtures("allowed")
def test_the_default_wait_comes_from_the_inbox_setting(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    assert daemon.daemon.settings.current.inbox.waiting_call_seconds == 55
    ok(cli, "config", "set", "inbox.waiting_call_seconds", "0")
    agent = register(cli)["agent_id"]
    assert ok(cli, "inbox", "--agent", agent, "--wait")["messages"] == []


def test_stopping_the_daemon_ends_a_wait(vox_home: Path, fakes: FakeEngine) -> None:
    running = DaemonThread(vox_home, fakes)
    running.start()
    client.call("config_set", {"key": "daemon.agents_allowed", "value": True})
    agent = client.call("register", {})["agent_id"]
    replies: list[dict[str, Any]] = []
    waiting = threading.Thread(
        target=lambda: replies.append(
            client.call("inbox", {"agent": agent, "wait": True})
        )
    )
    waiting.start()
    time.sleep(0.5)  # long enough for the call to be waiting; stop must end it
    running.stop()
    waiting.join(timeout=10)
    assert not waiting.is_alive()
    assert replies[0]["messages"] == []


# --- keeping messages -----------------------------------------------------------


def test_messages_and_agents_survive_a_daemon_restart(
    cli: CliRunner, vox_home: Path, fakes: FakeEngine
) -> None:
    first = DaemonThread(vox_home, fakes)
    first.start()
    ok(cli, "config", "set", "daemon.agents_allowed", "true")
    agent = register(cli, "/work/vox", "--session", "s1")["agent_id"]
    first.post(agent, "keep me")
    first.stop()
    second = DaemonThread(vox_home, fakes)
    second.start()
    try:
        assert register(cli, "/work/vox", "--session", "s1")["agent_id"] == agent
        [message] = ok(cli, "inbox", "--agent", agent)["messages"]
        assert message["text"] == "keep me"
    finally:
        second.stop()


@pytest.mark.usefixtures("allowed")
def test_messages_wait_for_a_closed_session_to_resume(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    agent = register(cli, "/work/vox", "--session", "s1")["agent_id"]
    ok(cli, "agent", "unregister", agent)
    daemon.post(agent, "while you were away")
    fakes.clock.advance(3 * 86400)
    resumed = register(cli, "/work/vox", "--session", "s1")
    assert resumed["agent_id"] == agent
    [message] = ok(cli, "inbox", "--agent", agent)["messages"]
    assert message["text"] == "while you were away"


@pytest.mark.usefixtures("allowed")
def test_a_closed_session_keeps_its_name_for_others(cli: CliRunner) -> None:
    first = register(cli, "/work/vox", "--session", "s1")
    ok(cli, "agent", "unregister", first["agent_id"])
    assert register(cli, "/work/vox", "--session", "s2")["name"] == "vox 2"


@pytest.mark.usefixtures("allowed")
def test_messages_are_deleted_after_the_lifetime(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    agent = register(cli)["agent_id"]
    daemon.post(agent, "old")
    ok(cli, "inbox", "--agent", agent)
    fakes.clock.advance(6 * 86400)
    assert len(ok(cli, "inbox", "--agent", agent, "--all")["messages"]) == 1
    fakes.clock.advance(2 * 86400)
    assert ok(cli, "inbox", "--agent", agent, "--all")["messages"] == []


@pytest.mark.usefixtures("allowed")
def test_a_session_closed_past_the_lifetime_is_forgotten(
    cli: CliRunner, fakes: FakeEngine
) -> None:
    agent = register(cli, "/work/vox", "--session", "s1")["agent_id"]
    ok(cli, "agent", "unregister", agent)
    fakes.clock.advance(8 * 86400)
    assert error_kind(cli, "inbox", "--agent", agent) == "unknown_agent"


@pytest.mark.usefixtures("allowed")
def test_the_lifetime_is_a_setting(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    ok(cli, "config", "set", "inbox.message_lifetime_days", "1")
    agent = register(cli)["agent_id"]
    daemon.post(agent, "short lived")
    fakes.clock.advance(2 * 86400)
    assert ok(cli, "inbox", "--agent", agent, "--all")["messages"] == []


# --- the Harness adapter interface ---------------------------------------------


@pytest.mark.usefixtures("allowed")
def test_registering_tells_the_adapter_and_reports_how_it_delivers(
    cli: CliRunner, fakes: FakeEngine
) -> None:
    reply = register(
        cli, "/work/vox", "--session", "s1", "--harness", "fake_harness", "--tty", "t1"
    )
    [seen] = fakes.harness.registered
    assert (seen.id, seen.session, seen.tty) == (reply["agent_id"], "s1", "t1")
    assert reply["delivery"] == {
        "wakes_idle": True,
        "mid_turn": False,
        "wait_only": False,
    }
    ok(cli, "agent", "unregister", reply["agent_id"])
    assert [a.id for a in fakes.harness.unregistered] == [reply["agent_id"]]


@pytest.mark.usefixtures("allowed")
def test_a_push_adapter_gets_the_message_and_the_inbox_marks_it_read(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    agent = register(cli, "/work/vox", "--harness", "fake_harness")["agent_id"]
    daemon.post(agent, "pushed")
    [(to, message)] = fakes.harness.delivered
    assert (to.id, message.text) == (agent, "pushed")
    assert ok(cli, "inbox", "--agent", agent)["messages"] == []
    assert len(ok(cli, "inbox", "--agent", agent, "--all")["messages"]) == 1


@pytest.mark.usefixtures("allowed")
def test_a_wait_only_adapter_is_never_pushed_to(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.harness.wait_only = True
    agent = register(cli, "/work/vox", "--harness", "fake_harness")["agent_id"]
    daemon.post(agent, "pull me")
    assert fakes.harness.delivered == []
    assert [m["text"] for m in ok(cli, "inbox", "--agent", agent)["messages"]] == [
        "pull me"
    ]


@pytest.mark.usefixtures("allowed")
def test_a_failed_push_leaves_the_message_in_the_inbox(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.harness.accept = False
    agent = register(cli, "/work/vox", "--harness", "fake_harness")["agent_id"]
    daemon.post(agent, "try again")
    assert len(fakes.harness.delivered) == 1
    assert len(ok(cli, "inbox", "--agent", agent)["messages"]) == 1


@pytest.mark.usefixtures("allowed")
def test_an_adapter_that_crashes_does_not_lose_the_message(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.harness.crash = True
    agent = register(cli, "/work/vox", "--harness", "fake_harness")["agent_id"]
    daemon.post(agent, "still here")
    assert len(ok(cli, "inbox", "--agent", agent)["messages"]) == 1


@pytest.mark.usefixtures("allowed")
def test_a_switched_off_adapter_is_left_alone(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    ok(cli, "config", "set", "adapters.fake_harness", "false")
    agent = register(cli, "/work/vox", "--harness", "fake_harness")["agent_id"]
    daemon.post(agent, "pull me")
    assert fakes.harness.registered == []
    assert fakes.harness.delivered == []
    assert len(ok(cli, "inbox", "--agent", agent)["messages"]) == 1


@pytest.mark.usefixtures("allowed")
def test_an_unknown_harness_still_registers_for_pulling(cli: CliRunner) -> None:
    reply = register(cli, "/work/vox", "--harness", "nobody")
    assert reply["delivery"] is None
