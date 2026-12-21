import time
from collections.abc import Callable

import pytest
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine
from vox.cli import app
from vox.engine import Cue


def wait_for(condition: Callable[[], object]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


def hold(fakes: FakeEngine, key: str, said: str = "hello there") -> None:
    fakes.speech_to_text.text = said
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press(key)
    wait_for(lambda: fakes.audio_in.recording)
    fakes.hotkeys.release(key)


def test_holding_right_command_pastes_the_text_without_enter(
    daemon: DaemonThread, fakes: FakeEngine
) -> None:
    hold(fakes, "right_command")
    wait_for(lambda: fakes.paste.pasted)
    assert fakes.paste.pasted == ["hello there"]
    assert fakes.paste.entered == [False]


def test_holding_right_option_pastes_and_presses_enter(
    daemon: DaemonThread, fakes: FakeEngine
) -> None:
    hold(fakes, "right_option")
    wait_for(lambda: fakes.paste.pasted)
    assert fakes.paste.entered == [True]


def test_the_toggle_key_starts_then_stops_a_dictation(
    daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.speech_to_text.text = "a long passage"
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_control")
    wait_for(lambda: fakes.audio_in.recording)
    fakes.hotkeys.release("right_control")
    fakes.hotkeys.press("right_control")
    wait_for(lambda: fakes.paste.pasted)
    assert fakes.paste.pasted == ["a long passage"]
    assert not fakes.audio_in.recording


def test_the_indicator_and_start_sound_come_with_the_mic_and_go_with_it(
    daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    wait_for(lambda: fakes.display.indicator_live)
    assert fakes.display.cues == [Cue.START]
    fakes.hotkeys.release("right_command")
    wait_for(lambda: fakes.display.indicator_changes == [True, False])


def test_the_indicator_shows_for_a_hand_dictation_too(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    cli.invoke(app, ["start"])
    assert fakes.display.indicator_live
    cli.invoke(app, ["stop"])
    assert not fakes.display.indicator_live


def test_another_key_while_held_cancels_and_pastes_nothing(
    daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    wait_for(lambda: fakes.audio_in.recording)
    fakes.hotkeys.press("key_8")
    wait_for(lambda: not fakes.audio_in.recording)
    fakes.hotkeys.release("right_command")
    wait_for(lambda: fakes.display.indicator_changes == [True, False])
    assert fakes.paste.pasted == []


def test_silence_pastes_nothing_and_says_so(
    daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.voice_detector.silent = True
    hold(fakes, "right_command")
    wait_for(lambda: fakes.display.notices)
    assert fakes.paste.pasted == []


def test_agent_keys_do_not_paste(daemon: DaemonThread, fakes: FakeEngine) -> None:
    fakes.audio_in.chunks = [b"\x01\x00"]
    fakes.hotkeys.press("right_command")
    fakes.hotkeys.press("right_option")
    wait_for(lambda: fakes.audio_in.recording)
    fakes.hotkeys.release("right_command")
    fakes.hotkeys.release("right_option")
    wait_for(lambda: fakes.display.indicator_changes == [True, False])
    assert fakes.paste.pasted == []


def test_keys_are_read_from_settings_and_changes_apply_live(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    assert (
        cli.invoke(app, ["config", "set", "keys.paste", "right_shift"]).exit_code == 0
    )
    hold(fakes, "right_command", said="old key")
    wait_for(lambda: fakes.display.indicator_changes == [True, False])
    assert fakes.paste.pasted == []  # the old key no longer pastes
    fakes.audio_in.chunks = [b"\x01\x00"]
    hold(fakes, "right_shift", said="shifted")
    wait_for(lambda: fakes.paste.pasted)
    assert fakes.paste.pasted == ["shifted"]


@pytest.mark.parametrize("value", ["hyper", ""])
def test_a_key_chord_setting_that_is_not_keys_is_refused(
    cli: CliRunner, daemon: DaemonThread, value: str
) -> None:
    result = cli.invoke(app, ["config", "set", "keys.toggle", value, "--json"])
    assert result.exit_code != 0
    assert "invalid_setting" in result.output


def test_a_hand_dictation_running_blocks_the_hotkey_with_a_notice(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    cli.invoke(app, ["start"])
    fakes.hotkeys.press("right_command")
    wait_for(lambda: fakes.display.notices)
    fakes.hotkeys.release("right_command")
    assert fakes.audio_in.recording  # the hand Dictation is untouched


def test_without_accessibility_the_daemon_runs_and_says_how_to_fix_it(
    cli: CliRunner, vox_home: object, fakes: FakeEngine
) -> None:
    fakes.hotkeys.deny = True
    running = DaemonThread(vox_home, fakes)  # type: ignore[arg-type]
    running.start()
    try:
        assert cli.invoke(app, ["status"]).exit_code == 0
        assert "Accessibility" in fakes.display.notices[0]
    finally:
        running.stop()


def test_the_display_is_closed_when_the_daemon_stops(
    vox_home: object, fakes: FakeEngine
) -> None:
    running = DaemonThread(vox_home, fakes)  # type: ignore[arg-type]
    running.start()
    running.stop()
    assert fakes.display.closed
    assert fakes.hotkeys.on_key is None
