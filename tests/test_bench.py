import json
import wave
from pathlib import Path

import pytest
from bench import (
    LONG,
    SHORT,
    compare,
    load_clips,
    misses,
    percentile,
    summarise,
    word_error_rate,
)
from bench.__main__ import ClipAudio, Rig, app, measure
from typer.testing import CliRunner

from tests.helpers import FakeSpeechToText, FakeVoiceDetector

COMMITTED = Path(__file__).parent.parent / "bench" / "clips"


def write_wav(
    path: Path, seconds: float, rate: int = 16_000, channels: int = 1
) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x01\x00" * int(seconds * rate) * channels)


def make_set(folder: Path, **clips: float) -> Path:
    for name, seconds in clips.items():
        write_wav(folder / f"{name}.wav", seconds)
    (folder / "manifest.json").write_text(
        json.dumps({f"{name}.wav": f"words of {name}" for name in clips})
    )
    return folder


def result(
    short_p50: float = 100, long_p90: float = 500, barge_in_p90: float = 30
) -> dict:
    return {
        "barge_in": {"n": 3, "p50": 20, "p90": barge_in_p90},
        "buckets": {
            SHORT: {"n": 3, "p50": short_p50, "p90": 200},
            LONG: {"n": 3, "p50": 400, "p90": long_p90},
        },
    }


def test_the_committed_synthetic_set_has_known_text_in_both_buckets() -> None:
    clips = load_clips(COMMITTED)
    assert all(clip.text for clip in clips)
    assert {clip.bucket for clip in clips} == {SHORT, LONG}


def test_clips_are_bucketed_by_length_in_manifest_order(tmp_path: Path) -> None:
    clips = load_clips(make_set(tmp_path, a=19.9, b=20.5))
    assert [(c.name, c.bucket) for c in clips] == [("a.wav", SHORT), ("b.wav", LONG)]
    assert clips[0].text == "words of a"


def test_a_clip_in_the_wrong_format_is_refused_before_timing(tmp_path: Path) -> None:
    write_wav(tmp_path / "x.wav", 1, rate=44_100)
    (tmp_path / "manifest.json").write_text('{"x.wav": "hi"}')
    with pytest.raises(ValueError, match="16 kHz"):
        load_clips(tmp_path)


def test_a_clip_past_forty_seconds_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="longer"):
        load_clips(make_set(tmp_path, x=41))


def test_percentiles_interpolate_between_ranks() -> None:
    assert percentile([10, 20, 30, 40, 50], 0.5) == 30
    assert percentile([0, 100], 0.9) == 90
    assert percentile([7], 0.9) == 7


def test_word_error_rate_counts_edits_ignoring_case_and_punctuation() -> None:
    assert word_error_rate("Hello there, world.", "hello there world") == 0
    assert word_error_rate("one two three four", "one too three") == 0.5


def test_summarise_gives_count_p50_p90_and_skips_empty_buckets() -> None:
    out = summarise({SHORT: [10, 20, 30], LONG: []})
    assert out == {SHORT: {"n": 3, "p50": 20, "p90": 28}}


def test_compare_flags_a_bucket_over_twenty_five_percent_slower() -> None:
    assert compare(result(100), result(126), 0.25)
    assert not compare(result(100), result(125), 0.25)


def test_compare_ignores_a_bucket_the_base_did_not_measure() -> None:
    assert not compare({"buckets": {}}, result(999), 0.25)


def test_the_absolute_bars_are_the_specs() -> None:
    assert not misses(result(150, 600))
    assert len(misses(result(151, 601))) == 2


def test_barge_in_must_be_cut_within_fifty_milliseconds_at_p90() -> None:
    assert not misses(result(barge_in_p90=50))
    assert misses(result(barge_in_p90=51))


def test_an_unmeasured_barge_in_misses_its_bar() -> None:
    unmeasured = result()
    del unmeasured["barge_in"]
    assert misses(unmeasured)


def test_the_dataset_is_a_view_and_its_wer_never_moves_the_bars() -> None:
    result = {
        "barge_in": {"n": 3, "p50": 20, "p90": 30},
        "buckets": {
            SHORT: {"n": 3, "p50": 100, "p90": 200},
            LONG: {"n": 3, "p50": 400, "p90": 500},
        },
        "word_error_rate": {SHORT: 0.9, LONG: 0.9},
    }
    assert misses(result) == []


def test_a_bucket_with_no_clips_misses_its_bar() -> None:
    assert misses({"buckets": {}})


def test_the_cli_exits_one_when_head_is_slower_than_base(tmp_path: Path) -> None:
    base, head = tmp_path / "base.json", tmp_path / "head.json"
    base.write_text(json.dumps(result(100)))
    head.write_text(json.dumps(result(200)))
    runner = CliRunner()
    assert runner.invoke(app, ["compare", str(base), str(head)]).exit_code == 1
    assert runner.invoke(app, ["compare", str(base), str(base)]).exit_code == 0


def test_the_cli_exits_one_when_a_bar_is_missed(tmp_path: Path) -> None:
    good, bad = tmp_path / "good.json", tmp_path / "bad.json"
    good.write_text(json.dumps(result(100, 500)))
    bad.write_text(json.dumps(result(100, 900)))
    runner = CliRunner()
    assert runner.invoke(app, ["bars", str(good)]).exit_code == 0
    assert runner.invoke(app, ["bars", str(bad)]).exit_code == 1


def test_a_replay_runs_the_whole_daemon_path_and_times_to_the_paste(
    tmp_path: Path, vox_home: Path
) -> None:
    stt = FakeSpeechToText(text="words of a")
    rig = Rig(FakeVoiceDetector(), stt, vox_home)
    rig.start()
    try:
        out = measure(rig, load_clips(make_set(tmp_path, a=1.0, b=21.0)), 2, str)
    finally:
        rig.stop()
    assert stt.prepared == 1
    assert out["startup_ms"] > 0
    assert out["buckets"][SHORT]["n"] == 2
    assert out["barge_in"]["n"] == 8  # the key press cut a playing reply every time
    assert out["buckets"][LONG]["n"] == 2
    assert out["clips"]["a.wav"]["word_error_rate"] == 0
    assert out["word_error_rate"] == {SHORT: 0, LONG: pytest.approx(1 / 3, abs=1e-3)}
    assert len(stt.heard[-1]) == 21 * 16_000 * 2


def test_a_replay_can_speak_the_clip_while_the_key_is_held(tmp_path: Path) -> None:
    clip = load_clips(make_set(tmp_path, a=3.0))[0]
    mic = ClipAudio(speed=5.0)
    mic.load(clip)
    mic.start()
    assert mic.read() == b""  # nothing has been said yet
    assert mic.delivered.wait(timeout=5)
    assert mic.read() == clip.audio  # all of it, by the time the key comes up
    mic.stop()


def fake_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """`bench run` on the fakes: no model is downloaded or loaded."""
    monkeypatch.setattr("bench.__main__.ensure_voice_model", lambda _models: None)
    monkeypatch.setattr("bench.__main__.ensure_speech_model", lambda _models: None)
    monkeypatch.setattr(
        "bench.__main__.SherpaVoiceDetector", lambda _models: FakeVoiceDetector()
    )
    monkeypatch.setattr(
        "bench.__main__.SherpaSpeechToText",
        lambda _models, **_: FakeSpeechToText(text="words of a"),
    )


def test_a_run_of_a_downloaded_set_writes_its_own_result_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "set").mkdir()
    clips = make_set(tmp_path / "set", a=1.0)
    (clips / "result-file").write_text("bench-other-result.json")
    done = CliRunner().invoke(
        app, ["run", "--clips", str(clips), "--repeats", "1", "--speed", "0"]
    )
    assert done.exit_code == 0
    assert list(json.loads((tmp_path / "bench-other-result.json").read_text()))
    assert not (tmp_path / "bench-result.json").exists()


def test_a_run_of_any_other_set_still_writes_bench_result_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "set").mkdir()
    clips = make_set(tmp_path / "set", a=1.0)
    done = CliRunner().invoke(
        app, ["run", "--clips", str(clips), "--repeats", "1", "--speed", "0"]
    )
    assert done.exit_code == 0
    assert (tmp_path / "bench-result.json").exists()


def test_an_explicit_out_wins_over_a_downloaded_sets_own_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "set").mkdir()
    clips = make_set(tmp_path / "set", a=1.0)
    (clips / "result-file").write_text("bench-other-result.json")
    done = CliRunner().invoke(
        app,
        ["run", "--clips", str(clips), "--repeats", "1", "--speed", "0"]
        + ["--out", str(tmp_path / "mine.json")],
    )
    assert done.exit_code == 0
    assert (tmp_path / "mine.json").exists()
    assert not (tmp_path / "bench-other-result.json").exists()
