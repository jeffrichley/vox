"""The `vox` command line."""

import asyncio
import contextlib
import json
import os
import shlex
import subprocess
import sys
import tomllib
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console

from vox import client, logs, report, updates
from vox.adapters import claude_code, codex, copilot, cursor
from vox.connection import Endpoint, vox_home
from vox.daemon import Daemon, DaemonAlreadyRunningError
from vox.engine import Engine, SystemClock
from vox.mcp_surface import serve_stdio
from vox.protocol import ProtocolError
from vox.settings import default_path

app = typer.Typer(help="Local voice dictation.")
config_app = typer.Typer(help="Read and change settings through the Daemon.")
app.add_typer(config_app, name="config")
agent_app = typer.Typer(help="Register agent sessions with the Daemon.")
app.add_typer(agent_app, name="agent")
install_app = typer.Typer(help="Install vox into an agent harness.")
app.add_typer(install_app, name="install")
hook_app = typer.Typer(help="The hooks a harness runs; not for typing.", hidden=True)
app.add_typer(hook_app, name="hook")
console = Console()
err_console = Console(stderr=True)

JsonFlag = Annotated[bool, typer.Option("--json", help="Print the reply as JSON.")]


def request(
    op: str, as_json: bool, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Call the Daemon; on an error print it (JSON or a line) and exit non-zero."""
    try:
        return client.call(op, args)
    except ProtocolError as error:
        if as_json:
            typer.echo(error.reply().model_dump_json())
        else:
            err_console.print(error.message, soft_wrap=True)
        raise typer.Exit(code=1) from error


@app.callback()
def main() -> None:
    """Local voice dictation."""


@app.command(name="version")
def show_version() -> None:
    """Print the installed version."""
    console.print(version("vox-core"))


@app.command()
def daemon() -> None:
    """Run the Daemon in this terminal; only one may run."""
    clock = SystemClock()
    try:
        engine = Engine.default()
        running = Daemon(
            engine,
            Endpoint.for_home(vox_home()),
            fetch_latest=updates.pypi_latest,
        )
        asyncio.run(running.serve())
    except DaemonAlreadyRunningError as error:
        err_console.print("A vox Daemon is already running.")
        raise typer.Exit(code=1) from error
    except Exception as error:
        path = logs.write_crash(logs.log_dir(), error, clock.now())
        err_console.print(f"vox crashed; report written to {path}. Run `vox report`.")
        raise typer.Exit(code=1) from error
    except KeyboardInterrupt:  # pragma: no cover
        pass


@app.command()
def mcp() -> None:
    """Run the MCP server on stdin and stdout; it talks to a running Daemon."""
    with contextlib.suppress(KeyboardInterrupt):  # pragma: no cover
        asyncio.run(serve_stdio())


@app.command()
def status(*, as_json: JsonFlag = False) -> None:
    """Show the Daemon's state."""
    reply = request("status", as_json)
    if as_json:
        typer.echo(json.dumps(reply))
        return
    state = "muted" if reply["muted"] else "listening"
    console.print(
        f"Daemon running (pid {reply['daemon']['pid']}), mic {reply['mic']}, {state}, "
        f"{reply['pending_questions']} pending Questions"
    )
    for question in reply["questions"]:
        console.print(f"  {question['agent']} asks: {question['text']}", markup=False)
    if reply["settings_error"]:
        err_console.print(
            f"Settings error, running the last good settings: {reply['settings_error']}",
            soft_wrap=True,
        )
    if reply["update_available"]:
        console.print(
            f"vox {reply['update_available']} is out; you have {version('vox-core')}."
        )
    for warning in reply["settings_warnings"]:
        err_console.print(f"Settings warning: {warning}", soft_wrap=True)


@app.command(name="report")
def make_report(
    output: Annotated[
        Path | None, typer.Option("--output", help="Where to write the bundle.")
    ] = None,
) -> None:
    """Bundle logs, crashes and settings, with no text, to attach to a GitHub issue."""
    now = SystemClock().now()
    target = output or Path(f"vox-report-{now.strftime('%Y%m%dT%H%M%S')}.zip")
    report.build_bundle(
        target,
        log_directory=logs.log_dir(),
        settings_path=default_path(),
        home=Path.home(),
        now=now,
    )
    console.print(
        f"Wrote {target}. It holds no transcribed or spoken text.", markup=False
    )
    console.print(
        "Attach it to a GitHub issue yourself; vox sends nothing.", markup=False
    )


@app.command()
def start(*, as_json: JsonFlag = False) -> None:
    """Start a Dictation by hand; `vox stop` ends it."""
    reply = request("start", as_json)
    if as_json:
        typer.echo(json.dumps(reply))
        return
    console.print(
        f"Listening (Dictation {reply['dictation_id']}). Say it, then `vox stop`."
    )


@app.command()
def stop(*, as_json: JsonFlag = False) -> None:
    """End the Dictation and print what was said."""
    reply = request("stop", as_json)
    typer.echo(json.dumps(reply) if as_json else reply["text"])


@app.command()
def text(*, as_json: JsonFlag = False) -> None:
    """Print the text of the last Dictation."""
    reply = request("text", as_json)
    typer.echo(json.dumps(reply) if as_json else reply["text"])


@install_app.command(name="opencode")
def install_opencode(
    config_dir: Annotated[
        Path | None,
        typer.Option(help="OpenCode's config folder; default ~/.config/opencode."),
    ] = None,
) -> None:
    """Install the OpenCode v2 plugin that registers sessions with vox."""
    from vox.adapters.opencode import install_plugin  # noqa: PLC0415

    target = install_plugin(config_dir or Path.home() / ".config" / "opencode")
    console.print(
        f"Installed {target}; restart OpenCode.", markup=False, soft_wrap=True
    )


AgentOption = Annotated[
    str,
    typer.Option(
        "--agent", envvar="VOX_AGENT", help="The agent ID from `vox agent register`."
    ),
]


@agent_app.command(name="register")
def agent_register(  # noqa: PLR0913  # each CLI option is a parameter
    session: Annotated[str | None, typer.Option(help="The session's ID.")] = None,
    harness: Annotated[str | None, typer.Option(help="The harness's name.")] = None,
    folder: Annotated[
        str | None, typer.Option(help="The session's folder; default here.")
    ] = None,
    tty: Annotated[str | None, typer.Option(help="The agent process's tty.")] = None,
    env: Annotated[
        list[str] | None, typer.Option(help="An environment variable, as KEY=VALUE.")
    ] = None,
    *,
    as_json: JsonFlag = False,
) -> None:
    """Register an agent session; prints its agent ID, to pass to `vox inbox`."""
    reply = request(
        "register",
        as_json,
        {
            "session": session,
            "harness": harness,
            "folder": os.getcwd() if folder is None else folder,
            "tty": tty,
            "env": dict(item.split("=", 1) for item in env or [] if "=" in item),
            "pid": os.getpid(),
        },
    )
    if as_json:
        typer.echo(json.dumps(reply))
        return
    console.print(f"{reply['agent_id']} ({reply['name']})", markup=False)


@agent_app.command(name="rename")
def agent_rename(
    name: Annotated[str, typer.Argument(help="What the person calls this agent.")],
    agent: AgentOption,
    *,
    as_json: JsonFlag = False,
) -> None:
    """Rename this agent, when the person tells it a name ("call yourself docs")."""
    reply = request("rename", as_json, {"agent": agent, "name": name})
    typer.echo(json.dumps(reply) if as_json else reply["name"])


@agent_app.command(name="unregister")
def agent_unregister(agent: str, *, as_json: JsonFlag = False) -> None:
    """Tell vox an agent session closed; its messages wait for it to resume."""
    reply = request("unregister", as_json, {"agent": agent})
    if as_json:
        typer.echo(json.dumps(reply))


@app.command()
def inbox(
    agent: AgentOption,
    timeout: Annotated[
        float | None, typer.Option(help="Seconds to wait; default `[inbox]`, 55.")
    ] = None,
    *,
    wait: Annotated[bool, typer.Option("--wait", help="Wait for a message.")] = False,
    all_messages: Annotated[
        bool, typer.Option("--all", help="Also re-read delivered messages.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """Read the messages spoken to an agent."""
    reply = request(
        "inbox",
        as_json,
        {"agent": agent, "wait": wait, "timeout": timeout, "all": all_messages},
    )
    if as_json:
        typer.echo(json.dumps(reply))
        return
    for message in reply["messages"]:
        console.print(f"[{message['kind']}] {message['text']}", markup=False)


@app.command()
def say(
    text: Annotated[str, typer.Argument(help="A short update, a sentence or two.")],
    agent: AgentOption,
    *,
    as_json: JsonFlag = False,
) -> None:
    """Say a short update aloud, with the agent's name first; prints its ID at once."""
    reply = request("say", as_json, {"agent": agent, "text": text})
    if as_json:
        typer.echo(json.dumps(reply))
        return
    console.print(reply["id"] + (" (muted, not spoken)" if reply["dropped"] else ""))


@app.command()
def mute(*, as_json: JsonFlag = False) -> None:
    """Silence every agent. Updates sent while muted are dropped."""
    reply = request("mute", as_json)
    typer.echo(
        json.dumps(reply) if as_json else "Muted. `vox unmute` turns speech back on."
    )


@app.command()
def unmute(*, as_json: JsonFlag = False) -> None:
    """Let agents speak again. Only you can: agents have no such tool."""
    reply = request("unmute", as_json)
    typer.echo(json.dumps(reply) if as_json else "Unmuted.")


@install_app.command(name="claude-code")
def install_claude_code() -> None:
    """Install the vox plugin into Claude Code: sessions register and hear you."""
    root = vox_home() / "claude-code-plugin"
    try:
        claude_code.install(
            root, vox=claude_code.vox_executable(), version=version("vox-core")
        )
    except claude_code.InstallError as error:
        err_console.print(str(error), soft_wrap=True)
        raise typer.Exit(code=1) from error
    console.print("Installed the vox plugin; new Claude Code sessions pick it up.")


@hook_app.command(name="claude-code")
def hook_claude_code(step: str) -> None:
    """Run one Claude Code hook step (`start`, `wait` or `end`); the event JSON is on stdin."""
    code = claude_code.run_hook(step, sys.stdin, sys.stderr, sys.stdout)
    raise typer.Exit(code=code)


@app.command()
def ask(
    text: Annotated[str, typer.Argument(help="The Question, one or two sentences.")],
    agent: AgentOption,
    timeout: Annotated[
        float | None,
        typer.Option(help="Seconds until it expires; default off, 0 never."),
    ] = None,
    open_mic: Annotated[
        bool, typer.Option("--open-mic", help="Open the mic after it is spoken.")
    ] = False,
    *,
    as_json: JsonFlag = False,
) -> None:
    """Ask the person a Question and keep working; prints the question ID."""
    reply = request(
        "ask",
        as_json,
        {"agent": agent, "text": text, "timeout": timeout, "open_mic": open_mic},
    )
    typer.echo(json.dumps(reply) if as_json else reply["question_id"])


@app.command()
def cancel(question: str, *, as_json: JsonFlag = False) -> None:
    """Withdraw a Question that no longer matters."""
    reply = request("cancel", as_json, {"question": question})
    if as_json:
        typer.echo(json.dumps(reply))


@install_app.command(name="codex")
def install_codex() -> None:
    """Install the hooks that register Codex sessions with vox."""
    path = codex.install_hooks(codex.codex_home(), codex.vox_program())
    console.print(f"Installed vox hooks in {path}", markup=False, soft_wrap=True)
    console.print(
        "Open `/hooks` in Codex once to trust them. A message spoken to a Codex "
        "session that is working waits for its turn to end.",
        markup=False,
        soft_wrap=True,
    )


@app.command(name="codex-hook", hidden=True)
def codex_hook(event: str) -> None:
    """Run by Codex's hooks (`session-start`, `session-end`); never fails Codex."""
    with contextlib.suppress(Exception):  # a hook must not break the Codex session
        _run_codex_hook(event)


def _run_codex_hook(event: str) -> None:
    payload = json.loads(sys.stdin.read() or "{}")
    session = payload.get("session_id") or os.environ.get("CODEX_THREAD_ID")
    if not session:
        return
    try:
        reply = client.call(
            "register",
            {
                "session": session,
                "harness": codex.HARNESS,
                "folder": payload.get("cwd") or os.getcwd(),
                "tty": codex.session_tty(os.getppid()),
                "env": codex.terminal_env(dict(os.environ)),
            },
        )
        if event == "session-end":
            client.call("unregister", {"agent": reply["agent_id"]})
    except ProtocolError:
        return  # no Daemon, or agents are not allowed: Codex runs on without vox


def _show(value: object) -> str:
    return json.dumps(value) if isinstance(value, (list, str)) else str(value).lower()


def _parse_value(raw: str) -> object:
    """A TOML value if `raw` is one (`true`, `30`, `["a"]`), else the plain string."""
    try:
        return tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        return raw


@config_app.command(name="list")
def config_list(*, as_json: JsonFlag = False) -> None:
    """List every setting and its value."""
    reply = request("config_list", as_json)
    if as_json:
        typer.echo(json.dumps(reply))
        return
    restart = set(reply["restart_only"])
    for key, value in reply["settings"].items():
        note = "  (takes effect on restart)" if key in restart else ""
        console.print(f"{key} = {_show(value)}{note}", markup=False, soft_wrap=True)


@config_app.command(name="get")
def config_get(key: str, *, as_json: JsonFlag = False) -> None:
    """Print one setting, like `speaking.voice`."""
    reply = request("config_get", as_json, {"key": key})
    if as_json:
        typer.echo(json.dumps(reply))
        return
    console.print(_show(reply["value"]), markup=False, soft_wrap=True)


@config_app.command(name="set")
def config_set(key: str, value: str, *, as_json: JsonFlag = False) -> None:
    """Change one setting, like `vox config set speaking.voice alba`."""
    reply = request(
        "config_set", as_json, {"key": key, "value": _parse_value(value), "who": "cli"}
    )
    if as_json:
        typer.echo(json.dumps(reply))
        return
    suffix = f" ({reply['message']})" if reply["message"] else ""
    console.print(
        f"{key} = {_show(reply['value'])}{suffix}", markup=False, soft_wrap=True
    )


def launch_editor(path: str) -> None:
    """Open `path` in `$VISUAL` or `$EDITOR`, else the system opener; wait for it."""
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if editor:
        subprocess.run([*shlex.split(editor), path], check=False)
    else:  # pragma: no cover  # needs a real desktop
        typer.launch(path, wait=True)


@config_app.command(name="edit")
def config_edit(*, as_json: JsonFlag = False) -> None:
    """Edit the settings file by hand; the Daemon picks the change up live."""
    before = request("config_list", as_json)
    launch_editor(before["path"])
    after = request("config_list", as_json)
    if as_json:
        typer.echo(json.dumps(after))
    if after["error"]:
        err_console.print(
            f"Settings error, keeping the last good settings: {after['error']}",
            soft_wrap=True,
        )
        raise typer.Exit(code=1)


HomeOption = Annotated[
    Path | None, typer.Option("--home", help="The harness's config folder.")
]


@install_app.command(name="copilot")
def install_copilot(home: HomeOption = None) -> None:
    """Install the Copilot CLI hooks (preview): sessions register, the agent waits in a background shell."""
    path = copilot.install(home)
    console.print(f"Installed Copilot CLI hooks (preview): {path}", markup=False)


@install_app.command(name="cursor")
def install_cursor(home: HomeOption = None) -> None:
    """Install the Cursor hooks and MCP server (preview): sessions register, the agent waits over MCP."""
    hooks_path, mcp_path = cursor.install(home)
    console.print(
        f"Installed Cursor hooks and MCP server (preview): {hooks_path}, {mcp_path}",
        markup=False,
    )


def _run_hook(handlers: dict[str, Any], event: str) -> None:
    """Read the harness's JSON from stdin, run its handler, print the JSON reply."""
    if event not in handlers:
        raise typer.BadParameter(f"event is one of: {', '.join(handlers)}")
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        payload = {}
    reply = handlers[event](payload if isinstance(payload, dict) else {})
    if reply:
        typer.echo(json.dumps(reply))


@hook_app.command(name="copilot")
def hook_copilot(event: str) -> None:
    """Copilot CLI hook: `start` or `end`."""
    _run_hook({"start": copilot.session_start, "end": copilot.session_end}, event)


@hook_app.command(name="cursor")
def hook_cursor(event: str) -> None:
    """Cursor hook: `start` or `end`."""
    _run_hook({"start": cursor.session_start, "end": cursor.session_end}, event)
