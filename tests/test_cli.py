from importlib.metadata import version

from typer.testing import CliRunner

from vox.cli import app


def test_version_prints_the_installed_version(cli: CliRunner) -> None:
    result = cli.invoke(app, ["version"])
    assert result.exit_code == 0
    assert version("vox-core") in result.output


def test_help_lists_the_version_command(cli: CliRunner) -> None:
    result = cli.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "version" in result.output
