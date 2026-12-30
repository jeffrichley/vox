"""One hand Dictation's audio, transcribed while the key is held.

The Daemon starts a `Capture` at key press. It reads what the mic kept every
`POLL_SECONDS`, cuts it into speech segments at the person's pauses and transcribes
each finished segment at once, so at release only the words still open are left to
transcribe.

A segment is not transcribed alone unless it, with the speech kept since the last
transcription, runs `MIN_CHUNK_SECONDS`: the model reads short bits worse than the
same words in one piece (on 320 LibriSpeech clips, cutting at every pause raised the
word error rate from 2.7% to 4.1%). The chunks' texts join, in order, with a space.
"""

import asyncio
import contextlib

from vox.engine import Engine

POLL_SECONDS = 0.1
MIN_CHUNK_SECONDS = 14.0
"""Speech to gather before transcribing it ahead of release (word error rate at 0.5 s
pauses: 14 s matched transcribing it all at release; 10 s and 6 s cost 0.2 to 0.4 points)."""
BYTES_PER_SECOND = 16_000 * 2


class Capture:
    """Reads, segments and transcribes one Dictation's audio."""

    def __init__(self, engine: Engine) -> None:
        """Capture from `engine`'s mic, whose capture has started."""
        self._audio_in = engine.audio_in
        self._speech_to_text = engine.speech_to_text
        self._segmenter = engine.voice_detector.segmenter()
        self._texts: list[str] = []
        self._speech_bytes = 0
        self._waiting: list[bytes] = []
        """Finished segments kept back until there is enough speech to transcribe."""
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
        """Keep `segments` back until a chunk of speech has gathered, then transcribe it."""
        self._waiting.extend(segments)
        waiting = sum(len(segment) for segment in self._waiting)
        if waiting >= MIN_CHUNK_SECONDS * BYTES_PER_SECOND:
            await self._transcribe_waiting()

    async def _transcribe_waiting(self) -> None:
        chunk, self._waiting = b"".join(self._waiting), []
        if not chunk:
            return
        self._speech_bytes += len(chunk)
        text = await asyncio.to_thread(self._speech_to_text.transcribe, chunk)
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
        self._waiting.extend(await asyncio.to_thread(self._segmenter.finish))
        await self._transcribe_waiting()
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
