import sys

import pytest

from vox.audio import SoundDeviceAudioIn
from vox.engine import MicPermissionError

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin", reason="the Mac mic runs on the Mac CI runner only"
)


def test_the_mac_mic_opens_or_refuses_with_a_permission_error() -> None:
    mic = SoundDeviceAudioIn()
    try:
        mic.open()
    except MicPermissionError:
        return  # a runner with no mic or no permission refuses, as the Daemon expects
    try:
        mic.start()
        mic.stop()
        assert isinstance(mic.read(), bytes)
    finally:
        mic.close()


def test_the_mac_mic_reports_a_delay_and_reopens_after_recovery() -> None:
    mic = SoundDeviceAudioIn()
    try:
        mic.open()
    except MicPermissionError:
        return
    try:
        assert 0 <= mic.delivery_delay() <= 1.0
        assert isinstance(mic.hearing(), bool)
        mic.recover()
        mic.start()
        mic.stop()
    finally:
        mic.close()
