import pytest

from vox.hotkeys import (
    Begin,
    Cancel,
    ChordError,
    Finish,
    HotkeyMachine,
    Mode,
    parse_chord,
)


def machine() -> HotkeyMachine:
    return HotkeyMachine(
        paste=parse_chord("right_command"),
        paste_and_enter=parse_chord("right_option"),
        agent=parse_chord("right_command+right_option"),
        toggle=parse_chord("right_control"),
    )


def test_a_chord_names_its_keys() -> None:
    assert parse_chord("right_option + space") == {"right_option", "space"}


def test_an_unknown_key_in_a_chord_is_refused_by_name() -> None:
    with pytest.raises(ChordError, match="hyper"):
        parse_chord("right_command+hyper")


def test_an_empty_chord_is_refused() -> None:
    with pytest.raises(ChordError):
        parse_chord("")


def test_holding_right_command_records_then_pastes_on_release() -> None:
    m = machine()
    assert m.feed("right_command", True) == [Begin()]
    assert m.feed("right_command", False) == [Finish(Mode.PASTE)]


def test_holding_right_option_pastes_and_presses_enter() -> None:
    m = machine()
    m.feed("right_option", True)
    assert m.feed("right_option", False) == [Finish(Mode.PASTE_AND_ENTER)]


def test_holding_both_keys_is_the_agent_mode_whichever_goes_down_first() -> None:
    m = machine()
    m.feed("right_option", True)
    m.feed("right_command", True)
    assert m.feed("right_command", False) == []
    assert m.feed("right_option", False) == [Finish(Mode.AGENT)]


def test_key_auto_repeat_changes_nothing() -> None:
    m = machine()
    m.feed("right_command", True)
    assert m.feed("right_command", True) == []


def test_another_key_while_held_cancels_and_release_then_does_nothing() -> None:
    m = machine()
    m.feed("right_command", True)
    assert m.feed("key_8", True) == [Cancel()]
    assert m.feed("key_8", False) == []
    assert m.feed("right_command", False) == []
    assert m.feed("right_command", True) == [Begin()]  # ready again


def test_a_key_that_is_not_a_dictation_key_does_nothing_alone() -> None:
    assert machine().feed("key_8", True) == []


def test_the_toggle_key_starts_then_stops_a_dictation() -> None:
    m = machine()
    assert m.feed("right_control", True) == [Begin()]
    assert m.feed("right_control", False) == []
    assert m.feed("key_8", True) == []  # typing during a toggle Dictation is fine
    assert m.feed("right_control", True) == [Finish(Mode.PASTE)]
    assert m.feed("right_control", False) == []
    assert m.feed("right_control", True) == [Begin()]


def test_a_toggle_chord_with_a_plain_key_fires_when_the_chord_completes() -> None:
    m = HotkeyMachine(
        paste=parse_chord("right_command"),
        paste_and_enter=parse_chord("right_option"),
        agent=parse_chord("right_command+right_option"),
        toggle=parse_chord("right_option+space"),
    )
    m.feed("right_option", True)  # starts a hold Dictation
    assert m.feed("space", True) == [Cancel(), Begin()]  # the toggle takes over
    assert m.feed("space", False) == []
    assert m.feed("right_option", False) == []
    assert m.feed("right_option", True) == []
    assert m.feed("space", True) == [Finish(Mode.PASTE)]  # toggled off


def test_a_begin_that_fails_leaves_the_keys_ignored_until_released() -> None:
    m = machine()
    m.feed("right_command", True)
    m.aborted()
    assert m.feed("right_command", False) == []
    assert m.feed("right_command", True) == [Begin()]
