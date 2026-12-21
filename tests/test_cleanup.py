import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.cleanup import apply_word_list, clean, read_word_list, strip_fillers
from vox.cli import app


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("Um, I think so.", "I think so."),
        ("So, um, I think so.", "So, I think so."),
        ("I think, uh, so", "I think, so"),
        ("I think so, erm.", "I think so."),
        ("Ummm hmm okay", "Okay"),
        ("umbrella and summit", "umbrella and summit"),
        ("Hello, world! How are you?", "Hello, world! How are you?"),
        ("um", ""),
    ],
)
def test_fillers_go_and_the_models_punctuation_stays(heard: str, expected: str) -> None:
    """Filler words are stripped; the model's punctuation is kept."""
    assert strip_fillers(heard) == expected


def test_a_listed_word_is_written_exactly_as_listed() -> None:
    """A word on the word list is written as listed, whatever case was heard."""
    text = "Restart the Daemon, run RUFF and Mypy."
    assert (
        apply_word_list(text, ["daemon", "ruff", "mypy"])
        == "Restart the daemon, run ruff and mypy."
    )


def test_a_listed_word_inside_another_word_is_left_alone() -> None:
    """The word list matches whole words only."""
    assert apply_word_list("daemonize it", ["daemon"]) == "daemonize it"


def test_a_listed_phrase_matches_across_spacing() -> None:
    """A phrase entry is written as listed."""
    assert apply_word_list("use Vox  Core now", ["vox core"]) == "use vox core now"


def test_clean_honours_the_filler_switch() -> None:
    """Filler cleanup off leaves fillers in; the word list still applies."""
    assert clean("um Ruff", words=["ruff"], fillers=False) == "um ruff"
    assert clean("um Ruff", words=["ruff"], fillers=True) == "ruff"


def test_word_list_file_skips_comments_and_blanks_and_may_be_missing(
    tmp_path: Path,
) -> None:
    """The word list is a data file: one entry per line, `#` comments skipped."""
    path = tmp_path / "words.txt"
    path.write_text("# mine\nruff\n\n  mypy  \n")
    assert read_word_list(path) == ["ruff", "mypy"]
    assert read_word_list(tmp_path / "absent.txt") == []


def dictate(cli: CliRunner, fakes: FakeEngine, heard: str) -> str:
    fakes.speech_to_text.text = heard
    fakes.audio_in.chunks = [b"\x01\x00"]
    cli.invoke(app, ["start"])
    return json.loads(cli.invoke(app, ["stop", "--json"]).output)["text"]


def test_a_dictation_is_cleaned_with_the_default_word_list_beside_settings(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine, tmp_path: Path
) -> None:
    """Stop returns cleaned text; the default list sits beside the settings file."""
    (daemon.daemon.settings.path.parent / "words.txt").write_text("ruff\ndaemon\n")
    assert (
        dictate(cli, fakes, "Um, run Ruff on the Daemon.") == "Run ruff on the daemon."
    )
    assert cli.invoke(app, ["text"]).output.strip() == "Run ruff on the daemon."


def test_settings_choose_the_list_path_and_switch_parts_off(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine, tmp_path: Path
) -> None:
    """`[engine]` holds the list's path, whether it is used, and filler cleanup."""
    custom = tmp_path / "mine.txt"
    custom.write_text("mypy\n")
    cli.invoke(app, ["config", "set", "engine.word_list_path", str(custom)])
    assert dictate(cli, fakes, "um MYPY") == "mypy"
    cli.invoke(app, ["config", "set", "engine.word_list", "false"])
    assert dictate(cli, fakes, "um MYPY") == "MYPY"
    cli.invoke(app, ["config", "set", "engine.filler_cleanup", "false"])
    assert dictate(cli, fakes, "um MYPY") == "um MYPY"
