"""Speaking what agents say: one reply at a time, never over a Dictation.

The Speaker keeps a queue of Utterances and plays them through the Engine's
`SpeechOut`. Two seams are left for later tickets: Questions join the same queue
with `kind="question"`; `cut()` silences what plays (Barge-in, called by the Daemon
when a dictation key goes down); and `_next` is the one place that picks which
Utterance goes first (speaking order across agents).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from vox import logs
from vox.engine import SpeechOut

logger = logging.getLogger("vox.speaker")

DICTATION_POLL_SECONDS = 0.05


@dataclass(frozen=True)
class Utterance:
    """One reply waiting to be spoken."""

    id: str
    agent_id: str
    text: str
    """What is said, the agent's name already first."""
    kind: Literal["update", "question"] = "update"
    question_id: str | None = None
    """The Question spoken, for `kind="question"`."""
    open_mic: bool = False
    """Whether the mic opens for the answer once a Question has been spoken."""


class Speaker:
    """Plays queued Utterances one at a time on a worker thread."""

    def __init__(  # noqa: PLR0913  # each is one seam, keyword-only
        self,
        out: SpeechOut,
        *,
        voice: Callable[[], str],
        dictating: Callable[[], bool],
        mic_off: Callable[[], None],
        mic_on: Callable[[], None],
        on_error: Callable[[str], None],
        listen: Callable[[Utterance], Awaitable[None]],
    ) -> None:
        """Speak through `out` with the voice `voice()` names at each play.

        `dictating()` says whether the person is dictating (replies wait). `mic_off`
        and `mic_on` close and reopen the mic around speech. `on_error` hears why a
        reply could not be spoken. After an open-mic Question is spoken to its end (not
        cut off) the mic is reopened and `listen` runs until the answer is in.
        """
        self._out = out
        self._voice = voice
        self._dictating = dictating
        self._mic_off = mic_off
        self._mic_on = mic_on
        self._on_error = on_error
        self._listen = listen
        self._was_cut = False
        self._queue: list[Utterance] = []
        self._wake = asyncio.Event()
        self.speaking: Utterance | None = None
        """The Utterance being spoken now."""

    @property
    def waiting(self) -> list[Utterance]:
        """The queued Utterances, next first."""
        return list(self._queue)

    def enqueue(self, utterance: Utterance) -> None:
        """Queue `utterance`; call on the Daemon's loop."""
        self._queue.append(utterance)
        self._wake.set()

    def clear(self) -> None:
        """Drop everything queued and cut what plays (mute)."""
        self._queue.clear()
        self.cut()

    def cut(self) -> None:
        """Silence what plays at once; a cut reply is not replayed."""
        if self.speaking:
            self._was_cut = True
            self._out.stop()

    def prepare(self) -> None:
        """Get the current voice ready (downloading it) ahead of its first play.

        Blocking: call from a thread. Raises what the voice or program raises.
        """
        self._out.prepare(self._voice())

    def _next(self) -> Utterance:
        return self._queue.pop(0)

    async def run(self) -> None:
        """Speak until cancelled."""
        while True:
            await self._wake.wait()
            self._wake.clear()
            await self._drain()

    async def _drain(self) -> None:
        spoke = False
        while self._queue:
            while self._dictating():  # the person always wins the mic
                await asyncio.sleep(DICTATION_POLL_SECONDS)
            if not self._queue:  # muted while we waited
                break
            utterance = self._next()
            if not spoke:
                self._mic_off()  # turn-based: no echo to cancel
                spoke = True
            self._was_cut = False
            self.speaking = utterance
            finished = False
            try:
                await asyncio.to_thread(self._out.speak, utterance.text, self._voice())
                finished = not self._was_cut
            except Exception as error:  # a voice failing must not stop the queue
                logger.warning("speech failed for %s: %s", utterance.id, error)
                self._on_error(str(error))
            finally:
                self.speaking = None
            logs.debug_text(logger, f"spoke {utterance.id}", utterance.text)
            if finished and utterance.kind == "question" and utterance.open_mic:
                self._mic_on()  # the answer needs the mic back before anything else
                spoke = False
                await self._listen(utterance)
        if spoke:
            self._mic_on()
