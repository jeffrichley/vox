import base64
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeOpenCodeServer
from vox.adapters import harness_adapters
from vox.adapters.opencode import SERVER_PASSWORD, SERVER_URL, OpenCodeAdapter
from vox.agents import Agent
from vox.cli import app
from vox.protocol import InboxMessage


def agent(env: dict[str, str], session: str | None = "ses_1") -> Agent:
    return Agent(
        id="a1",
        name="vox",
        harness="opencode",
        session=session,
        folder="/w",
        tty=None,
        env=env,
    )


def message(text: str = "hello", id: str = "m1") -> InboxMessage:
    return InboxMessage(
        id=id, kind="message", text=text, time=datetime(2026, 1, 1, tzinfo=UTC)
    )


def test_claims_opencode_with_push_flags() -> None:
    """OpenCode wakes idle sessions and steers working ones; it is not pull-only."""
    adapter = OpenCodeAdapter()
    assert (adapter.name, adapter.wakes_idle, adapter.mid_turn, adapter.wait_only) == (
        "opencode",
        True,
        True,
        False,
    )


def test_only_opencode_v2_is_claimed() -> None:
    """The only name registered for this ticket is opencode; no v1 alias exists."""
    assert [a.name for a in harness_adapters() if "opencode" in a.name] == ["opencode"]


def test_deliver_steers_the_session_with_the_message_id() -> None:
    """A message is POSTed to the session's synthetic route, steering, id for safe retries."""
    with FakeOpenCodeServer() as server:
        taken = OpenCodeAdapter().deliver(
            agent({SERVER_URL: server.url}), message("go on", "m7")
        )
    assert taken is True
    [request] = server.requests
    assert request.path == "/api/session/ses_1/synthetic"
    assert request.body == {
        "text": "go on",
        "delivery": "steer",
        "resume": True,
        "id": "m7",
    }
    assert request.authorization is None


def test_deliver_sends_the_server_password_as_basic_auth() -> None:
    """A password-protected server gets credentials."""
    with FakeOpenCodeServer() as server:
        OpenCodeAdapter().deliver(
            agent({SERVER_URL: server.url, SERVER_PASSWORD: "pw"}), message()
        )
    expected = "Basic " + base64.b64encode(b"opencode:pw").decode()
    assert server.requests[0].authorization == expected


def test_deliver_refused_by_the_server_keeps_the_message() -> None:
    """An error status is False, so the message stays in the Inbox."""
    with FakeOpenCodeServer(status=500) as server:
        assert (
            OpenCodeAdapter().deliver(agent({SERVER_URL: server.url}), message())
            is False
        )


def test_deliver_with_the_server_gone_keeps_the_message() -> None:
    """A dead server is False, not a crash."""
    with FakeOpenCodeServer() as server:
        url = server.url
    assert OpenCodeAdapter().deliver(agent({SERVER_URL: url}), message()) is False


@pytest.mark.parametrize(
    "env,session", [({}, "ses_1"), ({SERVER_URL: "http://x"}, None)]
)
def test_deliver_without_session_or_server_keeps_the_message(
    env: dict[str, str], session: str | None
) -> None:
    """Nothing to push to: False."""
    assert OpenCodeAdapter().deliver(agent(env, session), message()) is False


def test_register_and_unregister_are_harmless() -> None:
    """Pushes are stateless, so both calls just return."""
    adapter = OpenCodeAdapter()
    adapter.register(agent({}))
    adapter.unregister(agent({}))


def test_install_writes_the_plugin(cli: CliRunner, tmp_path: Path) -> None:
    """`vox install opencode` puts the plugin in OpenCode's plugin folder."""
    result = cli.invoke(app, ["install", "opencode", "--config-dir", str(tmp_path)])
    assert result.exit_code == 0
    plugin = (tmp_path / "plugins" / "vox.js").read_text()
    assert "agent" in plugin and "session.created" in plugin


def test_register_stores_env_given_on_the_command_line(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    """`vox agent register --env K=V` reaches the registered agent."""
    cli.invoke(app, ["config", "set", "daemon.agents_allowed", "true"])
    result = cli.invoke(
        app,
        [
            "agent",
            "register",
            "--harness",
            "x",
            "--session",
            "s",
            "--folder",
            "/w",
            "--env",
            "A=b=c",
            "--json",
        ],
    )
    agent_id = json.loads(result.output)["agent_id"]
    assert daemon.daemon.agents.get(agent_id).env == {"A": "b=c"}


def test_a_posted_message_reaches_the_opencode_session(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    """End to end: register as the plugin does, post to the Inbox, the fake server gets it."""
    daemon.daemon.engine.harnesses.append(OpenCodeAdapter())
    cli.invoke(app, ["config", "set", "daemon.agents_allowed", "true"])
    with FakeOpenCodeServer() as server:
        result = cli.invoke(
            app,
            [
                "agent",
                "register",
                "--harness",
                "opencode",
                "--session",
                "ses_9",
                "--folder",
                "/w/vox",
                "--env",
                f"{SERVER_URL}={server.url}",
                "--json",
            ],
        )
        reply = json.loads(result.output)
        assert reply["delivery"] == {
            "wakes_idle": True,
            "mid_turn": True,
            "wait_only": False,
        }
        daemon.post(reply["agent_id"], "wake up")
        for _ in range(100):
            if server.requests:
                break
            time.sleep(0.05)
    assert server.requests[0].path == "/api/session/ses_9/synthetic"
    assert server.requests[0].body["text"] == "wake up"
