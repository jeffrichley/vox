"""The real microphone, through PortAudio (the `sounddevice` library)."""

import threading
from typing import Any

from vox.engine import SAMPLE_RATE, MicPermissionError

BLOCK_SECONDS = 0.05


class SoundDeviceAudioIn:
    """Opens the mic once and keeps what it hears only between `start` and `stop`."""

    def __init__(self, device: int | str | None = None) -> None:
        """Use the input `device` (a name or index), the system default if None."""
        self._device = device
        self._stream: Any = None
        self._lock = threading.Lock()
        self._kept = bytearray()
        self._keeping = False

    def open(self) -> None:
        """Open the mic; refusal or a missing input device is a MicPermissionError."""
        if self._stream is not None:
            return
        import sounddevice  # noqa: PLC0415 - PortAudio loads only when a mic is wanted

        try:
            stream = sounddevice.RawInputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=int(SAMPLE_RATE * BLOCK_SECONDS),
                device=self._device,
                callback=self._on_block,
            )
            stream.start()
        except sounddevice.PortAudioError as error:
            raise MicPermissionError(str(error)) from error
        self._stream = stream

    def close(self) -> None:
        """Close the mic."""
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()

    def start(self) -> None:
        """Begin keeping what the mic hears, dropping anything kept before."""
        with self._lock:
            self._kept.clear()
            self._keeping = True

    def stop(self) -> None:
        """Stop keeping what the mic hears; what was kept stays readable."""
        with self._lock:
            self._keeping = False

    def read(self) -> bytes:
        """The audio kept since the last read."""
        with self._lock:
            data = bytes(self._kept)
            self._kept.clear()
        return data

    def _on_block(
        self,
        data: Any,  # noqa: ANN401 - PortAudio's buffer object, untyped
        frames: int,  # noqa: ARG002
        time: Any,  # noqa: ANN401, ARG002
        status: Any,  # noqa: ANN401, ARG002
    ) -> None:
        with self._lock:
            if self._keeping:
                self._kept += bytes(data)
