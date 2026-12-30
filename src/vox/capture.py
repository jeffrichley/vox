"""One hand Dictation's audio, transcribed while the key is held.

The Daemon starts a `Capture` at key press. It reads what the mic kept every
`POLL_SECONDS`, cuts it into speech segments at the person's pauses and transcribes
each finished segment at once, so at release only the words still open are left to
transcribe. The segments' texts join, in order, with a space.
"""

import asyncio
import contextlib

from vox.engine import Engine

POLL_SECONDS = 0.1


class Capture:
    """Reads, segments and transcribes one Dictation's audio."""

    def __init__(self, engine: Engine) -> None:
        """Capture from `engine`'s mic, whose capture has started."""
        self._audio_in = engine.audio_in
        self._speech_to_text = engine.speech_to_text
        self._segmenter = engine.voice_detector.segmenter()
        self._texts: list[str] = []
        self._speech_bytes = 0
        self._holding: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    def hold(self) -> None:
        """Start working while the key is held; needs a running event loop."""
        self._holding = asyncio.create_task(self._work_while_held())

    async def _work_while_held(self) -> None:
        while not self._stop.is_set():
            await self._take(self._read_all())
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), POLL_SECONDS)

    async def _take(self, audio: bytes) -> None:
        if audio:
            await self._transcribe(await asyncio.to_thread(self._segmenter.feed, audio))

    async def _transcribe(self, segments: list[bytes]) -> None:
        for segment in segments:
            self._speech_bytes += len(segment)
            text = await asyncio.to_thread(self._speech_to_text.transcribe, segment)
            if text:
                self._texts.append(text)

    async def release(self) -> tuple[str, int]:
        """Finish after the mic has stopped: the text, and the bytes of speech heard.

        Anything the mic still holds is read, so call this after `audio_in.stop()`.
        """
        self._stop.set()
        if self._holding:
            await self._holding
        await self._take(self._read_all())
        await self._transcribe(await asyncio.to_thread(self._segmenter.finish))
        return " ".join(self._texts), self._speech_bytes

    def _read_all(self) -> bytes:
        chunks = []
        while chunk := self._audio_in.read():
            chunks.append(chunk)
        return b"".join(chunks)

    def drop(self) -> None:
        """Abandon the Dictation: stop working and keep nothing."""
        self._stop.set()
        if self._holding:
            self._holding.cancel()
