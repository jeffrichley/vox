"""The real microphone, through PortAudio (the `sounddevice` library)."""

import json
import subprocess
import sys
import threading
from typing import Any

from vox.engine import SAMPLE_RATE, MicLostError, MicPermissionError

BLOCK_SECONDS = 0.05
BLUETOOTH_FALLBACK_DELAY = 0.2
"""Seconds to wait on a Bluetooth mic when macOS reports no latency for it."""
BLUETOOTH_MAX_DELAY = 1.0
PROFILER_SECONDS = 10


class SoundDeviceAudioIn:
    """Opens the mic once and keeps what it hears only between `start` and `stop`."""

    def __init__(self, device: int | str | None = None) -> None:
        """Use the input `device` (a name or index), the system default if None."""
        self._device = device
        self._stream: Any = None
        self._lock = threading.Lock()
        self._kept = bytearray()
        self._keeping = False
        self._heard = False
        self._delays: dict[str, float] = {}
        """Each mic's delivery delay, worked out once per device."""
        self._delay = 0.0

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
        self._delay = self._delay_of(stream)

    def recover(self) -> None:
        """Look for the mic again after sleep or a device change, then open it."""
        import sounddevice  # noqa: PLC0415

        self.close()
        # PortAudio keeps its device list until reinitialised, and only with no stream open.
        sounddevice._terminate()
        sounddevice._initialize()
        self._delays.clear()
        self.open()

    def hearing(self) -> bool:
        """Whether real audio, not silence, has arrived since `start`."""
        with self._lock:
            return self._heard

    def delivery_delay(self) -> float:
        """Seconds a Bluetooth mic still delivers after release; 0 for any other mic."""
        return self._delay

    def _delay_of(self, stream: Any) -> float:  # noqa: ANN401 - PortAudio's stream object
        import sounddevice  # noqa: PLC0415

        name = str(sounddevice.query_devices(stream.device, "input")["name"])
        if name not in self._delays:
            self._delays[name] = (
                _bluetooth_delay(stream.latency) if _is_bluetooth(name) else 0.0
            )
        return self._delays[name]

    def close(self) -> None:
        """Close the mic."""
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()

    def start(self) -> None:
        """Begin keeping what the mic hears, dropping anything kept before.

        Raises MicLostError if the stream has stopped, as after sleep or a device change.
        """
        stream = self._stream
        if stream is None or not stream.active:
            raise MicLostError("the mic stopped")
        with self._lock:
            self._kept.clear()
            self._heard = False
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
                chunk = bytes(data)
                self._kept += chunk
                if not self._heard and any(chunk):
                    self._heard = True


def _bluetooth_delay(reported: float) -> float:
    """The wait for a Bluetooth mic: the latency macOS reports for it, within bounds."""
    return (
        min(reported, BLUETOOTH_MAX_DELAY) if reported > 0 else BLUETOOTH_FALLBACK_DELAY
    )


def _is_bluetooth(name: str) -> bool:
    """Whether the input called `name` is a Bluetooth device (macOS only)."""
    if sys.platform != "darwin":
        return False
    try:
        out = subprocess.run(
            ["/usr/sbin/system_profiler", "SPAudioDataType", "-json"],
            capture_output=True,
            text=True,
            timeout=PROFILER_SECONDS,
            check=True,
        )
        groups = json.loads(out.stdout)["SPAudioDataType"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        return False
    return any(
        item.get("_name") == name
        and "bluetooth" in str(item.get("coreaudio_device_transport", "")).lower()
        for group in groups
        for item in group.get("_items", [])
    )
