"""A Dictation is transcribed while the key is held, so release waits only on the tail."""

import time

import pytest
from pytest import MonkeyPatch
from typer.testing import CliRunner

from tests.helpers import DaemonThread, FakeEngine, ok, wait_for

WORDS = {1: "alpha", 2: "bravo", 3: "charlie"}
ALPHA, BRAVO, CHARLIE = (bytes([n, 0]) for n in WORDS)


@pytest.fixture
def tiny_chunks(monkeypatch: MonkeyPatch) -> None:
    """Make any pause's speech long enough to transcribe alone (the test audio is tiny)."""
    monkeypatch.setattr("vox.capture.MIN_CHUNK_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def _each_sample_is_a_word(fakes: FakeEngine) -> None:
    """Audio transcribes to one word per 2-byte sample: 1 is alpha, 2 bravo, 3 charlie."""
    heard = fakes.speech_to_text.heard

    def transcribe(audio: bytes) -> str:
        heard.append(audio)
        return " ".join(WORDS[audio[i]] for i in range(0, len(audio), 2))

    # mypy forbids assigning to a method; a plain function is the simplest fake here
    fakes.speech_to_text.transcribe = transcribe  # type: ignore[method-assign]


def test_a_pause_while_held_is_transcribed_before_the_key_is_released(
    tiny_chunks: None, cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.voice_detector.cut_each_chunk = True
    ok(cli, "start")
    fakes.audio_in.chunks = [ALPHA]
    wait_for(lambda: fakes.speech_to_text.heard == [ALPHA])  # the key is still down
    assert ok(cli, "stop")["text"] == "alpha"


def test_release_transcribes_only_the_speech_still_open(
    tiny_chunks: None, cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.voice_detector.cut_each_chunk = True
    ok(cli, "start")
    fakes.audio_in.chunks = [ALPHA]
    wait_for(lambda: fakes.speech_to_text.heard == [ALPHA])
    fakes.voice_detector.cut_each_chunk = False  # the last words end with the key
    fakes.audio_in.chunks = [BRAVO, CHARLIE]
    wait_for(lambda: not fakes.audio_in.chunks)
    assert ok(cli, "stop")["text"] == "alpha bravo charlie"
    assert fakes.speech_to_text.heard == [ALPHA, BRAVO + CHARLIE]


def test_speech_in_several_pauses_reads_as_one_text_in_order(
    tiny_chunks: None, cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.voice_detector.cut_each_chunk = True
    fakes.audio_in.chunks = [ALPHA, BRAVO, CHARLIE]
    ok(cli, "start")
    assert ok(cli, "stop")["text"] == "alpha bravo charlie"


def test_silence_is_never_transcribed(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.voice_detector.silent = True
    fakes.audio_in.chunks = [b"\x00\x00", b"\x00\x00"]
    ok(cli, "start")
    assert ok(cli, "stop")["text"] == ""
    assert fakes.speech_to_text.heard == []


def test_words_of_one_dictation_do_not_reach_the_next(
    tiny_chunks: None, cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    fakes.voice_detector.cut_each_chunk = True
    ok(cli, "start")
    fakes.audio_in.chunks = [ALPHA]
    wait_for(lambda: fakes.speech_to_text.heard == [ALPHA])
    ok(cli, "stop")
    fakes.audio_in.chunks = [BRAVO]
    ok(cli, "start")
    assert ok(cli, "stop")["text"] == "bravo"


def test_short_speech_in_several_pauses_is_transcribed_in_one_piece_at_release(
    cli: CliRunner, daemon: DaemonThread, fakes: FakeEngine
) -> None:
    """Cutting short bits at every pause costs accuracy: the model needs the context."""
    fakes.voice_detector.cut_each_chunk = True
    ok(cli, "start")
    for word in (ALPHA, BRAVO, CHARLIE):  # one pause after each
        fakes.audio_in.chunks = [word]
        wait_for(lambda: not fakes.audio_in.chunks)
        time.sleep(0.25)  # a few polls: each word is read on its own
    assert ok(cli, "stop")["text"] == "alpha bravo charlie"
    assert fakes.speech_to_text.heard == [ALPHA + BRAVO + CHARLIE]
