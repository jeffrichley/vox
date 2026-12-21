from pathlib import Path

import pytest

from vox import voices


def test_the_default_voice_is_anna_and_five_voices_are_bundled() -> None:
    assert voices.DEFAULT_VOICE == "anna"
    assert set(voices.BUNDLED) == {"anna", "alba", "george", "michael", "vera"}


@pytest.mark.parametrize("name", ["cosette", "jean", "Jean"])
def test_voices_from_non_commercial_sources_are_never_shipped(name: str) -> None:
    assert not {"cosette", "jean"} & {*voices.BUNDLED, *voices.DOWNLOADED}
    with pytest.raises(voices.VoiceError):
        voices.choose(name)


def test_a_bundled_voice_needs_no_download_and_another_does() -> None:
    assert voices.choose("vera").needs_download is False
    assert voices.choose("eve").needs_download is True


def test_a_voice_file_beats_the_name(tmp_path: Path) -> None:
    saved = tmp_path / "me.safetensors"
    saved.write_bytes(b"x")
    choice = voices.choose("alba", str(saved))
    assert choice.spec == str(saved)
    assert choice.needs_download is False


def test_a_missing_voice_file_and_an_unknown_name_are_refused(tmp_path: Path) -> None:
    with pytest.raises(voices.VoiceError):
        voices.choose("anna", str(tmp_path / "gone.safetensors"))
    with pytest.raises(voices.VoiceError):
        voices.choose("nobody")


def test_the_readme_carries_the_model_and_voice_credit() -> None:
    readme = " ".join((Path(__file__).parent.parent / "README.md").read_text().split())
    assert "CC BY 4.0" in voices.CREDIT
    assert voices.CREDIT in readme
