"""The mic's lifecycle: opened when wanted, closed while vox speaks, kept across sleep.

One `Mic` stands between the Daemon and the Engine's `AudioIn`, so only it knows
whether the mic is open. A permission refused is a `ProtocolError` the Daemon can
answer with.
"""

import contextlib
import logging

from vox.engine import AudioIn, MicLostError, MicPermissionError
from vox.protocol import ErrorKind, ProtocolError

logger = logging.getLogger("vox.mic")


class Mic:
    """Opens, starts and closes the Engine's mic, and remembers whether it is open."""

    def __init__(self, audio_in: AudioIn) -> None:
        """Manage `audio_in`, which starts closed."""
        self._audio_in = audio_in
        self.is_open = False

    def open(self) -> None:
        """Open the mic if it is not open; raises ProtocolError without permission."""
        if self.is_open:
            return
        try:
            self._audio_in.open()
        except MicPermissionError as error:
            raise ProtocolError(ErrorKind.MIC_PERMISSION_NEEDED) from error
        self.is_open = True

    def start_capture(self) -> None:
        """Start keeping audio; a mic lost to sleep or a device change is reopened."""
        try:
            self._audio_in.start()
        except MicLostError:
            logger.info("mic lost; reopening the audio system")
            try:
                self._audio_in.recover()
            except MicPermissionError as error:
                raise ProtocolError(ErrorKind.MIC_PERMISSION_NEEDED) from error
            self._audio_in.start()

    def close(self) -> None:
        """Close the mic while vox speaks, so there is no echo to cancel."""
        if self.is_open:
            self._audio_in.close()
            self.is_open = False

    def reopen(self) -> None:
        """Open the mic again after speech; a refused permission is left for a Dictation."""
        with contextlib.suppress(ProtocolError):
            self.open()
