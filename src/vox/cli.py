"""The `vox` command line."""

from importlib.metadata import version

import typer
from rich.console import Console

app = typer.Typer(help="Local voice dictation.")
console = Console()


@app.callback()
def main() -> None:
    """Local voice dictation."""


@app.command(name="version")
def show_version() -> None:
    """Print the installed version."""
    console.print(version("vox-core"))
