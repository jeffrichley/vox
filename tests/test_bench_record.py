"""`just bench-record`: the session that records the bench's known-text lines."""

import contextlib
import json
import os
import sys
import threading
import time
import wave
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

import pytest
import typer
from bench import load_clips
from bench.record import LINES, KeyOrEnterTaker, Line, Recorder, app
from typer.testing import CliRunner

from tests.helpers import (
    FakeAudioIn,
    FakeHotkeys,
    FakeSpeechToText,
    FakeVoiceDetector,
)

ONE_SECOND = b"\x01\x00" * 16_000


@dataclass
class ScriptedTaker:
    """Hands over the takes a test queued, in order; records nothing."""

    takes: list[bytes] = field(default_factory=list)

    def take(self) -> bytes:
        if not self.takes:
            raise EOFError
        return self.takes.pop(0)


@dataclass
class ScriptedConsole:
    """Answers the session's questions from a script and keeps what it said."""

    answers: list[str] = field(default_factory=list)
    said: list[str] = field(default_factory=list)

    def say(self, text: str) -> None:
        self.said.append(text)

    def ask(self, prompt: str) -> str:
        self.said.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def output(self) -> str:
        return "\n".join(self.said)


READ_A = Line("short-1", "short", "Run the tests again.", asked=False)
READ_B = Line("short-2", "short", "Commit that and push it.", asked=False)
ASKED = Line("question-1", "question", "What did you work on today?", asked=True)


def make_session(
    folder: Path,
    takes: list[bytes],
    answers: list[str],
    heard: str = "run the tests again",
    lines: tuple[Line, ...] = (READ_A, READ_B),
) -> tuple[Recorder, ScriptedConsole]:
    console = ScriptedConsole(answers=answers)
    session = Recorder(
        folder,
        ScriptedTaker(takes),
        FakeVoiceDetector(),
        FakeSpeechToText(text=heard),
        console,
        lines,
    )
    return session, console


def manifest(folder: Path) -> dict[str, str]:
    return json.loads((folder / "manifest.json").read_text())


def test_there_are_thirty_three_lines_with_unique_ids_and_plain_text() -> None:
    assert len(LINES) == 33
    assert len({line.id for line in LINES}) == 33
    assert not any("{" in line.text or "}" in line.text for line in LINES)
    assert sum(line.asked for line in LINES) == 8


def test_a_good_take_is_saved_with_its_text_in_the_manifest(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path, [ONE_SECOND], [""], lines=(READ_A,))
    session.run()
    assert manifest(tmp_path) == {"short-1.wav": "Run the tests again."}
    with wave.open(str(tmp_path / "short-1.wav")) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (
            16_000,
            1,
            2,
        )
        assert wav.readframes(wav.getnframes()) == ONE_SECOND


def test_the_saved_clips_load_for_the_bench_unchanged(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path, [ONE_SECOND] * 2, ["", ""])
    session.run()
    clips = load_clips(tmp_path)
    assert [(c.name, c.text) for c in clips] == [
        ("short-1.wav", "Run the tests again."),
        ("short-2.wav", "Commit that and push it."),
    ]


def test_the_word_error_rate_of_the_take_is_shown(tmp_path: Path) -> None:
    session, console = make_session(
        tmp_path, [ONE_SECOND], ["s"], heard="run the test", lines=(READ_A,)
    )
    session.run()
    assert "50%" in console.output()


def test_a_misread_take_is_re_recorded_and_only_the_good_one_is_kept(
    tmp_path: Path,
) -> None:
    bad, good = b"\x02\x00" * 16_000, ONE_SECOND
    session, _ = make_session(tmp_path, [bad, good], ["r", ""], lines=(READ_A,))
    session.run()
    assert (tmp_path / "short-1.wav").read_bytes().endswith(good)
    assert manifest(tmp_path) == {"short-1.wav": "Run the tests again."}


def test_a_skipped_line_saves_nothing_and_the_next_line_comes(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path, [ONE_SECOND] * 2, ["s", ""])
    session.run()
    assert manifest(tmp_path) == {"short-2.wav": "Commit that and push it."}
    assert not (tmp_path / "short-1.wav").exists()


def test_running_again_skips_the_lines_already_saved(tmp_path: Path) -> None:
    first, _ = make_session(tmp_path, [ONE_SECOND] * 2, ["", "q"])
    first.run()
    taker = ScriptedTaker([ONE_SECOND])
    again = Recorder(
        tmp_path,
        taker,
        FakeVoiceDetector(),
        FakeSpeechToText(text="commit that and push it"),
        ScriptedConsole([""]),
        (READ_A, READ_B),
    )
    again.run()
    assert taker.takes == []
    assert list(manifest(tmp_path)) == ["short-1.wav", "short-2.wav"]


def test_saving_keeps_clips_already_in_the_manifest(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text('{"short.wav": "the synthetic one"}')
    session, _ = make_session(tmp_path, [ONE_SECOND], [""], lines=(READ_A,))
    session.run()
    assert list(manifest(tmp_path)) == ["short.wav", "short-1.wav"]


def test_a_take_with_no_speech_is_asked_for_again_without_a_prompt(
    tmp_path: Path,
) -> None:
    session, console = make_session(
        tmp_path, [ONE_SECOND, ONE_SECOND], [], lines=(READ_A,)
    )
    session.voice_detector = FakeVoiceDetector(silent=True)
    session.run()  # both takes heard nothing: it never offered to save, then ran dry
    assert not (tmp_path / "manifest.json").exists()
    assert console.answers == []


def test_a_slip_of_the_key_is_taken_again_without_a_prompt(tmp_path: Path) -> None:
    session, console = make_session(
        tmp_path, [b"\x01\x00" * 100, ONE_SECOND], [""], lines=(READ_A,)
    )
    session.run()
    assert (tmp_path / "short-1.wav").read_bytes().endswith(ONE_SECOND)
    assert console.answers == []


def test_stray_text_on_a_read_line_asks_again_and_saves_the_line_text(
    tmp_path: Path,
) -> None:
    session, _ = make_session(tmp_path, [ONE_SECOND], ["oops", ""], lines=(READ_A,))
    session.run()
    assert manifest(tmp_path) == {"short-1.wav": "Run the tests again."}


def test_a_mic_that_cannot_be_opened_ends_the_run_with_one_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import bench.record as record

    class Refusing:
        def open(self) -> None:
            raise ValueError("Multiple input devices found for 'Mac'")

    monkeypatch.setattr(record, "audio_in_for", lambda _mic: Refusing())
    with pytest.raises(typer.Exit) as stopped:
        record.open_mic("Mac")
    assert stopped.value.exit_code == 1


def test_a_take_past_forty_seconds_is_refused_and_taken_again(tmp_path: Path) -> None:
    too_long = b"\x01\x00" * 16_000 * 41
    session, _ = make_session(tmp_path, [too_long, ONE_SECOND], [""], lines=(READ_A,))
    session.run()
    assert (tmp_path / "short-1.wav").read_bytes().endswith(ONE_SECOND)
    assert load_clips(tmp_path)


def test_an_answered_question_is_saved_with_what_was_said(tmp_path: Path) -> None:
    session, _ = make_session(
        tmp_path,
        [ONE_SECOND],
        ["I fixed the build"],
        heard="i fixed the bill",
        lines=(ASKED,),
    )
    session.run()
    assert manifest(tmp_path) == {"question-1.wav": "I fixed the build"}


def test_an_answered_question_with_a_bare_enter_saves_what_was_heard(
    tmp_path: Path,
) -> None:
    session, _ = make_session(
        tmp_path, [ONE_SECOND], [""], heard="I fixed the build", lines=(ASKED,)
    )
    session.run()
    assert manifest(tmp_path) == {"question-1.wav": "I fixed the build"}


def test_quitting_stops_the_session_and_keeps_what_was_saved(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path, [ONE_SECOND] * 2, ["", "q"])
    assert session.run() == 1
    assert list(manifest(tmp_path)) == ["short-1.wav"]


def test_the_mic_is_chosen_by_part_of_its_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    chosen: list[object] = []

    class Mic:
        def __init__(self, device: object = None) -> None:
            chosen.append(device)

    import bench.record as record

    monkeypatch.setattr(record, "SoundDeviceAudioIn", Mic)
    monkeypatch.setattr(
        record, "build_session", lambda *_: pytest.fail("not under test")
    )
    record.audio_in_for("MacBook")
    record.audio_in_for(None)
    assert chosen == ["MacBook", None]


def test_the_cli_runs_a_session_on_the_folder_and_mic_it_is_given(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import bench.record as record

    seen: dict[str, object] = {}

    def fake_build(folder: Path, mic: str | None) -> Recorder:
        seen.update(folder=folder, mic=mic)
        return make_session(folder, [ONE_SECOND], [""], lines=(READ_A,))[0]

    monkeypatch.setattr(record, "build_session", fake_build)
    result = CliRunner().invoke(app, ["--clips", str(tmp_path), "--mic", "MacBook"])
    assert result.exit_code == 0
    assert seen == {"folder": tmp_path, "mic": "MacBook"}
    assert manifest(tmp_path) == {"short-1.wav": "Run the tests again."}


@pytest.fixture
def stdin() -> Iterator[tuple[TextIO, int]]:
    """A stand-in for the terminal: a pipe whose write end the test holds."""
    if sys.platform == "win32":
        pytest.skip("select() on a pipe is POSIX only; the recorder runs on the Mac")
    read, write = os.pipe()
    with os.fdopen(read) as reader:
        yield reader, write
    with contextlib.suppress(OSError):  # a test may have closed it already
        os.close(write)


def after_recording_starts(mic: FakeAudioIn, then: Callable[[], None]) -> None:
    """Run `then` from another thread once the mic is recording."""

    def wait() -> None:
        while not mic.recording:
            time.sleep(0.005)
        then()

    threading.Thread(target=wait, daemon=True).start()


def test_a_take_lasts_while_the_dictation_key_is_held(
    stdin: tuple[TextIO, int],
) -> None:
    mic = FakeAudioIn(chunks=[ONE_SECOND])
    keys = FakeHotkeys()
    taker = KeyOrEnterTaker(mic, keys, ScriptedConsole(), stdin[0])
    after_recording_starts(mic, lambda: keys.release("right_command"))
    threading.Timer(0.02, keys.press, ("right_command",)).start()
    assert taker.take() == ONE_SECOND
    assert not mic.recording


def test_a_take_runs_from_one_enter_to_the_next(stdin: tuple[TextIO, int]) -> None:
    mic = FakeAudioIn(chunks=[ONE_SECOND])
    taker = KeyOrEnterTaker(mic, FakeHotkeys(), ScriptedConsole(), stdin[0])
    after_recording_starts(mic, lambda: os.write(stdin[1], b"\n"))
    os.write(stdin[1], b"\n")
    assert taker.take() == ONE_SECOND


def test_other_keys_do_not_start_a_take(stdin: tuple[TextIO, int]) -> None:
    mic = FakeAudioIn(chunks=[ONE_SECOND])
    keys = FakeHotkeys()
    taker = KeyOrEnterTaker(mic, keys, ScriptedConsole(), stdin[0])
    threading.Timer(0.02, keys.press, ("left_shift",)).start()
    threading.Timer(0.1, os.write, (stdin[1], b"\n")).start()
    after_recording_starts(mic, lambda: os.write(stdin[1], b"\n"))
    taker.take()
    assert mic.started_at  # started by Enter, once the shift key had been ignored


def test_without_key_permission_enter_still_works_and_says_so(
    stdin: tuple[TextIO, int],
) -> None:
    console = ScriptedConsole()
    mic = FakeAudioIn(chunks=[ONE_SECOND])
    taker = KeyOrEnterTaker(mic, FakeHotkeys(deny=True), console, stdin[0])
    after_recording_starts(mic, lambda: os.write(stdin[1], b"\n"))
    os.write(stdin[1], b"\n")
    assert taker.take() == ONE_SECOND
    assert "Enter" in console.output()


def test_a_closed_terminal_ends_the_session(stdin: tuple[TextIO, int]) -> None:
    taker = KeyOrEnterTaker(FakeAudioIn(), FakeHotkeys(), ScriptedConsole(), stdin[0])
    os.close(stdin[1])
    with pytest.raises(EOFError):
        taker.take()
