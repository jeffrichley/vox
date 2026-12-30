"""Voice detection (Silero) and speech-to-text (Parakeet v3 int8), both on sherpa-onnx.

The models load in `prepare`, once at Daemon start, so a Dictation touches no network.
Settings (threads, thresholds) are constructor parameters.
"""

import os
from pathlib import Path
from typing import Any

import numpy as np

from vox.engine import SAMPLE_RATE
from vox.models import ensure_speech_model, ensure_voice_model
from vox.pcm import from_floats, to_floats

VAD_WINDOW = 512
MIN_SPEECH_SECONDS = 0.25
SPEECH_THREADS = min(12, os.cpu_count() or 4)
"""CPU threads for the speech model: 4 took 275 ms for 18 s of audio on the M5 Max, 12 took 178."""
MAX_DICTATION_SECONDS = 120
"""The longest unbroken speech a segmenter's buffer holds (finished segments are taken out)."""


class SherpaVoiceDetector:
    """Silero voice detection, run through sherpa-onnx."""

    def __init__(
        self,
        models: Path,
        threshold: float = 0.5,
        min_silence_seconds: float = 0.5,
    ) -> None:
        """Keep models under `models`; `threshold` is how sure Silero must be."""
        self._models = models
        self._threshold = threshold
        self._min_silence = min_silence_seconds
        self._model: Path | None = None

    def prepare(self) -> None:
        """Find (or download) the Silero model."""
        self._model = ensure_voice_model(self._models)

    def _detector(self, seconds: float, min_speech_seconds: float) -> Any:  # noqa: ANN401 - sherpa's object
        import sherpa_onnx  # noqa: PLC0415 - loaded only with the real Engine

        config: Any = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(self._model)
        config.silero_vad.threshold = self._threshold
        config.silero_vad.min_silence_duration = self._min_silence
        config.silero_vad.min_speech_duration = min_speech_seconds
        config.silero_vad.window_size = VAD_WINDOW
        config.sample_rate = SAMPLE_RATE
        return sherpa_onnx.VoiceActivityDetector(
            config, buffer_size_in_seconds=seconds + 1
        )

    def has_speech(self, audio: bytes) -> bool:
        """Whether someone speaks in `audio` (give it about half a second or more)."""
        samples = to_floats(audio)
        detector = self._detector(len(samples) / SAMPLE_RATE, 0.05)
        for start in range(0, len(samples) - VAD_WINDOW + 1, VAD_WINDOW):
            detector.accept_waveform(samples[start : start + VAD_WINDOW])
        return bool(detector.is_speech_detected())

    def segmenter(self) -> "SherpaSegmenter":
        """A segmenter for one Dictation, fed while the key is held."""
        return SherpaSegmenter(
            self._detector(MAX_DICTATION_SECONDS, MIN_SPEECH_SECONDS)
        )

    def speech_only(self, audio: bytes) -> bytes:
        """`audio` with the silence cut out; empty if nobody spoke."""
        samples = to_floats(audio)
        detector = self._detector(len(samples) / SAMPLE_RATE, MIN_SPEECH_SECONDS)
        for start in range(0, len(samples), VAD_WINDOW):
            detector.accept_waveform(samples[start : start + VAD_WINDOW])
        detector.flush()
        kept: list[Any] = []
        while not detector.empty():
            kept.append(np.asarray(detector.front.samples, dtype=np.float32))
            detector.pop()
        return from_floats(np.concatenate(kept)) if kept else b""


class SherpaSegmenter:
    """One Dictation's audio, cut into speech segments as it is fed."""

    def __init__(self, detector: Any) -> None:  # noqa: ANN401 - sherpa's object
        """Cut with `detector`, a sherpa-onnx voice activity detector."""
        self._detector = detector
        self._pending = np.empty(0, dtype=np.float32)

    def feed(self, audio: bytes) -> list[bytes]:
        """The segments that `audio` completed; a partial window waits for the next call."""
        samples = np.concatenate([self._pending, to_floats(audio)])
        whole = len(samples) // VAD_WINDOW * VAD_WINDOW
        self._pending = samples[whole:]
        for start in range(0, whole, VAD_WINDOW):
            self._detector.accept_waveform(samples[start : start + VAD_WINDOW])
        return self._taken()

    def finish(self) -> list[bytes]:
        """The speech still open at the end of the audio."""
        if len(self._pending):
            self._detector.accept_waveform(self._pending)
            self._pending = np.empty(0, dtype=np.float32)
        self._detector.flush()
        return self._taken()

    def _taken(self) -> list[bytes]:
        segments = []
        while not self._detector.empty():
            segments.append(
                from_floats(np.asarray(self._detector.front.samples, dtype=np.float32))
            )
            self._detector.pop()
        return segments


class SherpaSpeechToText:
    """Parakeet v3 int8 through sherpa-onnx, on the CPU."""

    def __init__(self, models: Path, num_threads: int = SPEECH_THREADS) -> None:
        """Keep models under `models`; run on `num_threads` CPU threads."""
        self._models = models
        self._num_threads = num_threads
        self._recognizer: Any = None

    def prepare(self) -> None:
        """Download the model if missing, then load it."""
        import sherpa_onnx  # noqa: PLC0415 - loaded only with the real Engine

        folder = ensure_speech_model(self._models)
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(folder / "encoder.int8.onnx"),
            decoder=str(folder / "decoder.int8.onnx"),
            joiner=str(folder / "joiner.int8.onnx"),
            tokens=str(folder / "tokens.txt"),
            num_threads=self._num_threads,
            sample_rate=SAMPLE_RATE,
            model_type="nemo_transducer",
        )

    def transcribe(self, audio: bytes) -> str:
        """The text spoken in `audio`."""
        stream = self._recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, to_floats(audio))
        self._recognizer.decode_stream(stream)
        text: str = stream.result.text
        return text.strip()
