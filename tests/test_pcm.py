import numpy as np

from vox.pcm import from_floats, to_floats


def pcm(*samples: int) -> bytes:
    return np.array(samples, dtype=np.int16).tobytes()


def test_samples_become_floats_between_minus_one_and_one() -> None:
    floats = to_floats(pcm(0, 16384, -32768))
    assert floats.dtype == np.float32
    assert floats.tolist() == [0.0, 0.5, -1.0]


def test_a_dangling_odd_byte_is_dropped() -> None:
    assert len(to_floats(pcm(1, 2) + b"\x07")) == 2


def test_floats_round_trip_to_the_same_samples() -> None:
    audio = pcm(0, 1, -1, 12345, -32768, 32767)
    assert from_floats(to_floats(audio)) == audio


def test_floats_past_full_scale_are_clipped_not_wrapped() -> None:
    assert from_floats(np.array([2.0, -2.0], dtype=np.float32)) == pcm(32767, -32768)
