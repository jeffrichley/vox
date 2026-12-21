"""Speaking what agents say: one reply at a time, never over a Dictation.

The Speaker keeps a queue of Utterances and plays them through the Engine's
`SpeechOut`. Two seams are left for later tickets: Questions join the same queue
with `kind="question"`; `cut()` silences what plays (Barge-in, called by the Daemon
when a dictation key goes down); and `_next` is the one place that picks which
Utterance goes first (speaking order across agents: the `[speaking] order` setting,
Questions, the agent in focus, the oldest).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from vox import logs
from vox.engine import SpeechOut

logger = logging.getLogger("vox.speaker")

DICTATION_POLL_SECONDS = 0.05
MIN_TO_CHOOSE = 2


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


def _fits(rule: str, utterance: Utterance, focused: str | None) -> bool:
    match rule:
        case "questions":
            return utterance.kind == "question"
        case "focused":
            return focused is not None and utterance.agent_id == focused
        case _:  # "oldest": the first one queued
            return True


@dataclass(frozen=True)
class SpeakerHooks:
    """Everything the Speaker asks of the code around it, in one place."""

    voice: Callable[[], str]
    """The voice to speak with, named afresh at each play."""
    dictating: Callable[[], bool]
    """Whether the person is dictating: replies wait."""
    mic_off: Callable[[], None]
    """Close the mic before speech starts."""
    mic_on: Callable[[], None]
    """Reopen the mic once speech is over."""
    on_error: Callable[[str], None]
    """Hears why a reply could not be spoken."""
    listen: Callable[[Utterance], Awaitable[None]]
    """Runs until the answer is in, after an open-mic Question is spoken to its end
    (not cut off) and the mic is back."""
    order: Callable[[], Sequence[str]] = lambda: ("questions", "focused", "oldest")
    """The speaking order: `questions`, `focused`, `oldest`."""
    focused: Callable[[], str | None] = lambda: None
    """The agent in focus; it may block: it runs on a thread, and only when two or
    more replies wait."""
    on_start: Callable[[Utterance], None] = lambda _: None
    """Hears each Utterance as it begins."""
    on_end: Callable[[Utterance], None] = lambda _: None
    """Hears each Utterance as it ends."""


class Speaker:
    """Plays queued Utterances one at a time on a worker thread."""

    def __init__(self, out: SpeechOut, hooks: SpeakerHooks) -> None:
        """Speak through `out`, asking `hooks` for everything else."""
        self._out = out
        self._hooks = hooks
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
        self._out.prepare(self._hooks.voice())

    def _next(self, focused: str | None = None) -> Utterance:
        """Take the Utterance to speak: the first that fits the earliest rule in `order`.

        `oldest` (and anything the order leaves out) falls back to the oldest queued.
        """
        for rule in self._hooks.order():
            for utterance in self._queue:
                if _fits(rule, utterance, focused):
                    self._queue.remove(utterance)
                    return utterance
        return self._queue.pop(0)

    async def _in_focus(self) -> str | None:
        """Who is in focus, asked only when the answer can change the pick."""
        if len(self._queue) < MIN_TO_CHOOSE or "focused" not in self._hooks.order():
            return None
        try:
            return await asyncio.to_thread(self._hooks.focused)
        except Exception:  # not knowing the focus must not stop the queue
            logger.exception("could not read focus")
            return None

    async def run(self) -> None:
        """Speak until cancelled."""
        while True:
            await self._wake.wait()
            self._wake.clear()
            await self._drain()

    @staticmethod
    def _notify(hear: Callable[[Utterance], None], utterance: Utterance) -> None:
        try:
            hear(utterance)
        except Exception:  # a listener failing must not stop the queue
            logger.exception("speaker listener failed for %s", utterance.id)

    async def _drain(self) -> None:
        spoke = False
        while self._queue:
            while self._hooks.dictating():  # the person always wins the mic
                await asyncio.sleep(DICTATION_POLL_SECONDS)
            if not self._queue:  # muted while we waited
                break
            utterance = self._next(await self._in_focus())
            if not spoke:
                self._hooks.mic_off()  # turn-based: no echo to cancel
                spoke = True
            self._was_cut = False
            self.speaking = utterance
            finished = False
            self._notify(self._hooks.on_start, utterance)
            try:
                await asyncio.to_thread(
                    self._out.speak, utterance.text, self._hooks.voice()
                )
                finished = not self._was_cut
            except Exception as error:  # a voice failing must not stop the queue
                logger.warning("speech failed for %s: %s", utterance.id, error)
                self._hooks.on_error(str(error))
            finally:
                self.speaking = None
                self._notify(self._hooks.on_end, utterance)
            logs.debug_text(logger, f"spoke {utterance.id}", utterance.text)
            if finished and utterance.kind == "question" and utterance.open_mic:
                self._hooks.mic_on()  # the answer needs the mic back before anything else
                spoke = False
                await self._hooks.listen(utterance)
        if spoke:
            self._hooks.mic_on()
