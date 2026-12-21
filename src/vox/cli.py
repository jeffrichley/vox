"""The `vox` command line."""

import asyncio
import contextlib
import json
from importlib.metadata import version
from typing import Annotated, Any

import typer
from rich.console import Console

from vox import client
from vox.connection import Endpoint, vox_home
from vox.daemon import Daemon, DaemonAlreadyRunningError
from vox.engine import Engine
from vox.mcp_surface import serve_stdio
from vox.protocol import ProtocolError

app = typer.Typer(help="Local voice dictation.")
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
    try:
        asyncio.run(Daemon(Engine.default(), Endpoint.for_home(vox_home())).serve())
    except DaemonAlreadyRunningError as error:
        err_console.print("A vox Daemon is already running.")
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
