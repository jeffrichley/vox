import sys

import pytest

from vox.pocket import PocketSpeechOut

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the Mac speech output runs on the Mac CI runner only",
)


def test_the_speech_output_cuts_and_closes_with_nothing_playing(
    tmp_path: object,
) -> None:
    out = PocketSpeechOut(tmp_path)  # type: ignore[arg-type]
    out.stop()  # starts no program, plays no sound
    out.close()
