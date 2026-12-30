"""The segmenter hands the voice detector whole windows and gives back finished speech."""

from types import SimpleNamespace

import numpy as np

from vox.pcm import to_floats
from vox.speech import VAD_WINDOW, SherpaSegmenter


class StubDetector:
    """A voice activity detector that calls a segment done every `every` windows."""

    def __init__(self, every: int = 0) -> None:
        self.every = every
        self.windows: list[int] = []
        self.done: list[SimpleNamespace] = []
        self.flushed = False

    def accept_waveform(self, samples: np.ndarray) -> None:
        self.windows.append(len(samples))
        if self.every and len(self.windows) % self.every == 0:
            self.done.append(SimpleNamespace(samples=samples))

    def flush(self) -> None:
        self.flushed = True

    def empty(self) -> bool:
        return not self.done

    @property
    def front(self) -> SimpleNamespace:
        return self.done[0]

    def pop(self) -> None:
        self.done.pop(0)


def audio(samples: int) -> bytes:
    return b"\x01\x00" * samples


def test_audio_is_fed_in_whole_windows_and_the_rest_waits_for_the_next_call() -> None:
    detector = StubDetector()
    segmenter = SherpaSegmenter(detector)
    segmenter.feed(audio(VAD_WINDOW + 100))
    assert detector.windows == [VAD_WINDOW]
    segmenter.feed(audio(VAD_WINDOW - 100))
    assert detector.windows == [VAD_WINDOW, VAD_WINDOW]


def test_finish_feeds_the_leftover_and_flushes() -> None:
    detector = StubDetector()
    segmenter = SherpaSegmenter(detector)
    segmenter.feed(audio(VAD_WINDOW + 100))
    segmenter.finish()
    assert detector.windows == [VAD_WINDOW, 100]
    assert detector.flushed


def test_a_finished_segment_comes_back_once_as_audio() -> None:
    detector = StubDetector(every=1)
    segmenter = SherpaSegmenter(detector)
    [segment] = segmenter.feed(audio(VAD_WINDOW))
    assert len(to_floats(segment)) == VAD_WINDOW
    assert segmenter.finish() == []
