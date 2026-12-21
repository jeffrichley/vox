import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread
from vox import client
from vox.adapters import claude_code, harness_adapters
from vox.adapters.claude_code import ClaudeCodeAdapter
from vox.cli import app
from vox.protocol import InboxMessage


def event(session: str = "s1", cwd: str = "/work/vox") -> str:
    return json.dumps({"session_id": session, "cwd": cwd})


def interactive(**more: str) -> dict[str, str]:
    """The environment of a person's own `claude` session."""
    return {
        "CLAUDE_CODE_ENTRYPOINT": "cli",
        "CLAUDE_PID": str(os.getpid()),
        "HC_TERMINAL_ID": "pane-7",
        **more,
    }


def hook(cli: CliRunner, step: str, env: dict[str, str], session: str = "s1") -> Any:
    return cli.invoke(app, ["hook", "claude-code", step], input=event(session), env=env)


@pytest.fixture
def allowed(daemon: DaemonThread) -> DaemonThread:
    client.call("config_set", {"key": "daemon.agents_allowed", "value": True})
    return daemon


@pytest.fixture(autouse=True)
def _no_ps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(claude_code, "tty_of", lambda pid: "ttys009")  # noqa: ARG005


def agent_of(session: str = "s1") -> str:
    reply = client.call("register", {"session": session, "harness": "claude-code"})
    return str(reply["agent_id"])


def agent_registered(session: str) -> bool:
    """Whether the Daemon already knows `session` (asking registers it, so ask last)."""
    reply = client.call("register", {"session": session, "harness": "claude-code"})
    return bool(reply["resumed"])


# --- the adapter ------------------------------------------------------------------


def test_claude_code_is_a_pull_only_adapter_the_real_engine_runs() -> None:
    adapter = ClaudeCodeAdapter()
    assert adapter.wait_only
    assert adapter.name == "claude-code"
    assert any(isinstance(a, ClaudeCodeAdapter) for a in harness_adapters())
    message = InboxMessage(
        id="m", kind="message", text="hi", time="2026-01-01T00:00:00Z"
    )  # type: ignore[arg-type]
    assert not adapter.deliver(None, message)  # type: ignore[arg-type]
    adapter.register(None)  # type: ignore[arg-type]
    adapter.unregister(None)  # type: ignore[arg-type]


# --- the plugin -------------------------------------------------------------------


def test_the_plugin_closes_the_session_at_session_end(tmp_path: Path) -> None:
    root = claude_code.write_plugin(tmp_path, "/bin/vox", "1.2.3")
    config = json.loads(
        (root / "plugins/vox/hooks/hooks.json").read_text(encoding="utf-8")
    )["hooks"]
    [end] = [h for g in config["SessionEnd"] for h in g["hooks"]]
    assert end["command"].endswith("hook claude-code end")
    assert not end.get("asyncRewake")


def test_the_plugin_arms_a_waiting_hook_on_all_three_events(tmp_path: Path) -> None:
    root = claude_code.write_plugin(tmp_path, "/bin/vox", "1.2.3")
    config = json.loads(
        (root / "plugins/vox/hooks/hooks.json").read_text(encoding="utf-8")
    )["hooks"]
    assert set(config) == {"SessionStart", "PostToolUse", "Stop", "SessionEnd"}
    for name, groups in config.items():
        if name == "SessionEnd":
            continue
        waits = [h for g in groups for h in g["hooks"] if h.get("asyncRewake")]
        assert len(waits) == 1, name
        assert waits[0]["rewakeSummary"] == "🎙 vox"
        assert waits[0]["command"].endswith("hook claude-code wait")
    start = config["SessionStart"][0]["hooks"][0]
    assert start["command"].endswith("hook claude-code start")
    assert not start.get("asyncRewake")


def test_the_plugin_is_a_local_marketplace(tmp_path: Path) -> None:
    claude_code.write_plugin(tmp_path, "/bin/vox", "1.2.3")
    market = json.loads((tmp_path / ".claude-plugin/marketplace.json").read_text())
    manifest = json.loads(
        (tmp_path / "plugins/vox/.claude-plugin/plugin.json").read_text()
    )
    assert market["plugins"][0]["name"] == manifest["name"] == "vox"
    assert manifest["version"] == "1.2.3"


def test_a_vox_path_with_spaces_is_quoted_in_the_hook_command() -> None:
    assert claude_code.hook_command("/My Apps/vox", "wait").startswith("'/My Apps/vox'")


class Runner:
    """Stands in for the `claude` CLI: records its commands."""

    def __init__(self, fail_on: str | None = None) -> None:
        self.commands: list[list[str]] = []
        self.fail_on = fail_on

    def __call__(self, cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        self.commands.append(cmd)
        failed = self.fail_on is not None and self.fail_on in cmd
        return subprocess.CompletedProcess(
            cmd, 1 if failed else 0, "", "boom" if failed else ""
        )


def test_install_adds_the_marketplace_then_installs_the_plugin(tmp_path: Path) -> None:
    run = Runner()
    claude_code.install(tmp_path, vox="/bin/vox", version="1", claude="claude", run=run)
    assert [c[1:4] for c in run.commands] == [
        ["plugin", "marketplace", "add"],
        ["plugin", "install", "vox@vox-local"],
    ]
    assert (tmp_path / "plugins/vox/hooks/hooks.json").exists()


def test_install_reports_a_failing_claude_command(tmp_path: Path) -> None:
    with pytest.raises(claude_code.InstallError, match="boom"):
        claude_code.install(
            tmp_path,
            vox="v",
            version="1",
            claude="claude",
            run=Runner(fail_on="install"),
        )


def test_install_refuses_when_claude_code_is_missing(
    cli: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    result = cli.invoke(app, ["install", "claude-code"])
    assert result.exit_code == 1
    assert "claude" in result.stderr


def test_install_through_the_cli_runs_the_claude_cli(
    cli: CliRunner, monkeypatch: pytest.MonkeyPatch, vox_home: Path
) -> None:
    run = Runner()
    real = claude_code.install
    monkeypatch.setattr(
        claude_code, "install", lambda *a, **k: real(*a, **k, claude="claude", run=run)
    )
    result = cli.invoke(app, ["install", "claude-code"])
    assert result.exit_code == 0
    assert len(run.commands) == 2
    assert (vox_home / "claude-code-plugin/.claude-plugin/marketplace.json").exists()


# --- registering at SessionStart --------------------------------------------------


@pytest.mark.usefixtures("allowed")
def test_a_session_registers_with_its_id_folder_tty_and_terminal_env(
    cli: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict[str, Any]] = []
    real = client.call

    def spy(op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        sent.append({"op": op, **(args or {})})
        return real(op, args)

    monkeypatch.setattr(client, "call", spy)
    result = hook(cli, "start", interactive(TERM_PROGRAM="ghostty", HOME="/h"))
    assert result.exit_code == 0
    assert sent == [
        {
            "op": "register",
            "session": "s1",
            "harness": "claude-code",
            "folder": "/work/vox",
            "tty": "ttys009",
            "env": {"HC_TERMINAL_ID": "pane-7", "TERM_PROGRAM": "ghostty"},
        }
    ]


@pytest.mark.usefixtures("allowed")
def test_a_resumed_session_keeps_its_agent(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    hook(cli, "start", interactive())
    first = client.call("register", {"session": "s1", "harness": "claude-code"})
    hook(cli, "start", interactive())
    second = client.call("register", {"session": "s1", "harness": "claude-code"})
    assert first["agent_id"] == second["agent_id"]
    assert second["resumed"]


@pytest.mark.usefixtures("allowed")
def test_the_session_is_told_the_rules(cli: CliRunner) -> None:
    result = hook(cli, "start", interactive())
    context = json.loads(result.stdout)["hookSpecificOutput"]
    assert context["hookEventName"] == "SessionStart"
    assert context["additionalContext"] == claude_code.rules(
        "vox"
    )  # named for its folder


@pytest.mark.usefixtures("allowed")
def test_a_scripted_session_is_not_registered(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    env = interactive(CLAUDE_CODE_ENTRYPOINT="sdk-cli")
    result = hook(cli, "start", env)
    assert result.exit_code == 0
    assert result.stdout == ""
    assert not agent_registered("s1")


def test_start_stays_quiet_when_agents_are_not_allowed(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = hook(cli, "start", interactive())
    assert (result.exit_code, result.stdout) == (0, "")


def test_start_stays_quiet_with_no_daemon(cli: CliRunner) -> None:
    result = hook(cli, "start", interactive())
    assert (result.exit_code, result.stdout) == (0, "")


# --- ending -----------------------------------------------------------------------


def test_session_end_unregisters_the_session(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    hook(cli, "start", interactive())
    agent = agent_of()
    assert [a.id for a in allowed.daemon.agents.running()] == [agent]
    result = hook(cli, "end", interactive())
    assert (result.exit_code, result.stdout) == (0, "")
    assert allowed.daemon.agents.running() == []


def test_a_resumed_session_after_end_is_the_same_agent(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    hook(cli, "start", interactive())
    agent = agent_of()
    hook(cli, "end", interactive())
    hook(cli, "start", interactive())
    assert [a.id for a in allowed.daemon.agents.running()] == [agent]


def test_end_leaves_other_sessions_running(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    hook(cli, "start", interactive(), session="other")
    hook(cli, "start", interactive())
    hook(cli, "end", interactive())
    assert [a.session for a in allowed.daemon.agents.running()] == ["other"]


def test_end_stays_quiet_with_no_daemon(cli: CliRunner) -> None:
    result = hook(cli, "end", interactive())
    assert (result.exit_code, result.stdout, result.stderr) == (0, "", "")


def test_end_stays_quiet_when_agents_are_not_allowed(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = hook(cli, "end", interactive())
    assert (result.exit_code, result.stdout) == (0, "")


def test_a_scripted_session_end_is_ignored(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    result = hook(cli, "end", {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})
    assert result.exit_code == 0
    assert not agent_registered("s1")


# --- waiting ----------------------------------------------------------------------


def test_a_message_wakes_the_session_by_exit_code_and_stderr(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    allowed.post(agent_of(), "run the tests")
    result = hook(cli, "wait", interactive())
    assert result.exit_code == 2
    assert "run the tests" in result.stderr


def test_a_message_arriving_while_it_waits_wakes_the_session(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    agent = agent_of()
    threading.Timer(0.3, allowed.post, args=(agent, "now please")).start()
    result = hook(cli, "wait", interactive())
    assert result.exit_code == 2
    assert "now please" in result.stderr


def test_two_messages_at_once_arrive_together(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    agent = agent_of()
    allowed.post(agent, "first thing")
    allowed.post(agent, "second thing")
    result = hook(cli, "wait", interactive())
    assert result.exit_code == 2
    assert "first thing" in result.stderr
    assert "second thing" in result.stderr


def test_a_second_message_in_the_turn_arrives_at_the_next_hook(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    agent = agent_of()
    allowed.post(agent, "first thing")
    first = hook(cli, "wait", interactive())  # SessionStart or Stop
    allowed.post(agent, "second thing")
    second = hook(cli, "wait", interactive())  # the PostToolUse that re-arms it
    assert "first thing" in first.stderr
    assert "second thing" in second.stderr
    assert "first thing" not in second.stderr


def test_an_answer_is_labelled_as_one(cli: CliRunner, allowed: DaemonThread) -> None:
    allowed.post(agent_of(), "yes the blue one", kind="answer", question_id="q1")
    result = hook(cli, "wait", interactive())
    assert "answered" in result.stderr
    assert "yes the blue one" in result.stderr


def test_only_one_hook_per_session_waits(cli: CliRunner, allowed: DaemonThread) -> None:
    agent = agent_of()
    first: list[Any] = []
    waiter = threading.Thread(
        target=lambda: first.append(hook(cli, "wait", interactive())), daemon=True
    )
    waiter.start()
    time.sleep(0.5)  # the first hook holds the session's waiter lock
    second = hook(cli, "wait", interactive())
    assert (second.exit_code, second.stderr) == (0, "")
    allowed.post(agent, "to the first")
    waiter.join(timeout=10)
    assert first[0].exit_code == 2


def test_another_session_waits_independently(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    allowed.post(agent_of("other"), "for the other one")
    result = hook(cli, "wait", interactive(), session="other")
    assert result.exit_code == 2


def test_a_scripted_session_never_waits(cli: CliRunner, allowed: DaemonThread) -> None:
    allowed.post(agent_of(), "unheard")
    env = interactive(CLAUDE_CODE_ENTRYPOINT="sdk-cli")
    result = hook(cli, "wait", env)
    assert (result.exit_code, result.stderr) == (0, "")
    assert not (Path(os.environ["VOX_HOME"]) / "claude-code").exists()


def test_wait_ends_quietly_with_no_daemon(cli: CliRunner) -> None:
    result = hook(cli, "wait", interactive())
    assert (result.exit_code, result.stderr) == (0, "")


def test_wait_ends_when_the_claude_process_is_gone(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    result = hook(cli, "wait", interactive(CLAUDE_PID=str(dead.pid)))
    assert (result.exit_code, result.stderr) == (0, "")


def test_wait_keeps_waiting_through_an_empty_reply(
    cli: CliRunner, allowed: DaemonThread
) -> None:
    client.call("config_set", {"key": "inbox.waiting_call_seconds", "value": 0})
    agent = agent_of()
    threading.Timer(0.3, allowed.post, args=(agent, "late")).start()
    result = hook(cli, "wait", interactive())
    assert result.exit_code == 2


def test_wait_ends_quietly_when_agents_are_not_allowed(
    cli: CliRunner, daemon: DaemonThread
) -> None:
    result = hook(cli, "wait", interactive())
    assert (result.exit_code, result.stderr) == (0, "")


def test_an_expired_question_is_reported(cli: CliRunner, allowed: DaemonThread) -> None:
    allowed.post(agent_of(), "no answer came", kind="expired", question_id="q1")
    result = hook(cli, "wait", interactive())
    assert "unanswered" in result.stderr
