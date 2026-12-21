import json
import sys
import textwrap
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.adapters import default_harnesses
from vox.adapters.codex import CodexAdapter, install_hooks, terminal_env
from vox.agents import Agent
from vox.cli import app
from vox.protocol import InboxMessage

FAKE_CODEX = textwrap.dedent(
    """
    import json, os, sys
    with open(os.environ["FAKE_CODEX_LOG"], "a") as log:
        log.write(json.dumps(sys.argv[1:]) + "\\n")
    sys.exit(int(os.environ.get("FAKE_CODEX_EXIT", "0")))
    """
)
THREAD = "019d-thread"


@pytest.fixture
def codex_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log = tmp_path / "codex-calls.jsonl"
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    return log


@pytest.fixture
def fake_codex(tmp_path: Path, codex_log: Path) -> CodexAdapter:  # noqa: ARG001 - sets the env
    script = tmp_path / "codex.py"
    script.write_text(FAKE_CODEX)
    return CodexAdapter([sys.executable, str(script)])


def calls(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def agent(session: str | None = THREAD) -> Agent:
    return Agent(
        id="a1", name="vox", harness="codex", session=session, folder="/w", tty=None
    )


def message(text: str = "run the tests", kind: str = "message") -> InboxMessage:
    return InboxMessage(id="m1", kind=kind, text=text, time=datetime.now(UTC))  # type: ignore[arg-type]


# --- the adapter ------------------------------------------------------------------


def test_the_adapter_wakes_idle_sessions_but_cannot_reach_a_working_one() -> None:
    adapter = CodexAdapter()
    assert adapter.name == "codex"
    assert (adapter.wakes_idle, adapter.mid_turn, adapter.wait_only) == (
        True,
        False,
        False,
    )


def test_codex_is_one_of_the_adapters_the_real_engine_starts_with() -> None:
    assert "codex" in [adapter.name for adapter in default_harnesses()]


def test_deliver_pushes_the_message_with_codex_queue_on_the_thread(
    fake_codex: CodexAdapter, codex_log: Path
) -> None:
    assert fake_codex.deliver(agent(), message("run the tests")) is True
    [argv] = calls(codex_log)
    assert argv[:3] == ["queue", "--thread", THREAD]
    assert "run the tests" in argv[argv.index("--message") + 1]


def test_a_refused_push_keeps_the_message_in_the_inbox(
    fake_codex: CodexAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_EXIT", "1")
    assert fake_codex.deliver(agent(), message()) is False


def test_a_missing_codex_command_is_not_a_crash(tmp_path: Path) -> None:
    adapter = CodexAdapter([str(tmp_path / "no-such-codex")])
    assert adapter.deliver(agent(), message()) is False


def test_an_agent_without_a_thread_is_not_pushed_to(
    fake_codex: CodexAdapter, codex_log: Path
) -> None:
    assert fake_codex.deliver(agent(session=None), message()) is False
    assert calls(codex_log) == []


def test_a_slow_push_is_given_up_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "slow.py"
    script.write_text("import time; time.sleep(30)")
    monkeypatch.setattr("vox.adapters.codex.PUSH_SECONDS", 0.2)
    assert (
        CodexAdapter([sys.executable, str(script)]).deliver(agent(), message()) is False
    )


# --- vox install codex -------------------------------------------------------------


def hook_commands(path: Path, event: str) -> list[str]:
    hooks = json.loads(path.read_text())["hooks"][event]
    return [h["command"] for group in hooks for h in group["hooks"]]


def test_install_writes_the_session_hooks(
    cli: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    result = cli.invoke(app, ["install", "codex"])
    assert result.exit_code == 0, result.output
    path = tmp_path / "codex" / "hooks.json"
    [start] = hook_commands(path, "SessionStart")
    [end] = hook_commands(path, "SessionEnd")
    assert start.endswith("codex-hook session-start")
    assert end.endswith("codex-hook session-end")


def test_install_twice_keeps_one_hook_and_other_peoples_hooks(tmp_path: Path) -> None:
    other = {"hooks": [{"type": "command", "command": "echo mine"}]}
    (tmp_path / "hooks.json").write_text(
        json.dumps({"hooks": {"SessionStart": [other]}})
    )
    install_hooks(tmp_path, "vox")
    install_hooks(tmp_path, "vox")
    commands = hook_commands(tmp_path / "hooks.json", "SessionStart")
    assert commands == ["echo mine", "vox codex-hook session-start"]


def test_the_terminal_is_read_from_the_environment() -> None:
    env = {
        "TERM_PROGRAM": "ghostty",
        "TMUX_PANE": "%3",
        "SECRET_TOKEN": "x",
        "PATH": "/bin",
    }
    assert terminal_env(env) == {"TERM_PROGRAM": "ghostty", "TMUX_PANE": "%3"}


# --- the hooks, against a running Daemon -------------------------------------------


@pytest.fixture
def codex_daemon(
    vox_home: Path, fakes: FakeEngine, fake_codex: CodexAdapter
) -> Iterator[DaemonThread]:
    running = DaemonThread(vox_home, fakes)
    running.daemon.engine.harnesses = [fake_codex]
    running.start()
    running.daemon.settings.set("daemon.agents_allowed", True, who="test")
    yield running
    running.stop()


def hook(cli: CliRunner, event: str, **payload: Any) -> int:
    body = json.dumps({"session_id": THREAD, "cwd": "/work/vox", **payload})
    return cli.invoke(app, ["codex-hook", event], input=body).exit_code


def known_agent(cli: CliRunner) -> dict[str, Any]:
    """Register the thread again: the Daemon answers with the agent the hook made."""
    result = cli.invoke(
        app,
        [
            "agent",
            "register",
            "--session",
            THREAD,
            "--harness",
            "codex",
            "--folder",
            "/work/vox",
            "--json",
        ],
    )
    reply: dict[str, Any] = json.loads(result.output)
    return reply


def wait_for_calls(log: Path) -> list[list[str]]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if found := calls(log):
            return found
        time.sleep(0.02)
    return []


def test_a_session_registers_with_its_thread_id_and_a_spoken_message_wakes_it(
    cli: CliRunner, codex_daemon: DaemonThread, codex_log: Path
) -> None:
    assert hook(cli, "session-start") == 0
    known = known_agent(cli)
    assert known["resumed"] is True
    codex_daemon.post(known["agent_id"], "go ahead")
    [argv] = wait_for_calls(codex_log)
    assert argv[:3] == ["queue", "--thread", THREAD]


def test_session_end_closes_the_session(
    cli: CliRunner, codex_daemon: DaemonThread
) -> None:
    hook(cli, "session-start")
    assert hook(cli, "session-end") == 0
    assert known_agent(cli)["resumed"] is True


def test_a_hook_never_fails_codex_when_the_daemon_is_not_running(
    cli: CliRunner,
) -> None:
    assert hook(cli, "session-start") == 0


def test_a_hook_never_fails_codex_on_bad_input(cli: CliRunner) -> None:
    assert (
        cli.invoke(app, ["codex-hook", "session-start"], input="not json").exit_code
        == 0
    )
