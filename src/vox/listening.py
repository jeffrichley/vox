"""Listening for the answer to an open-mic Question.

After vox speaks a Question with `open_mic`, the mic opens by itself and the
`AnswerListener` hears the person answer: it ends with the answer after a spell of
quiet, or gives up with the Question still pending when nobody speaks or a dictation
key takes the mic. Only the listener knows which Question the mic is listening for.
"""

import asyncio
from collections.abc import Awaitable, Callable

from vox.agents import AgentStore, Question
from vox.engine import SAMPLE_RATE, Cue, Engine
from vox.mic import Mic
from vox.protocol import ProtocolError
from vox.settings import SettingsStore
from vox.speaker import Utterance

LISTEN_POLL_SECONDS = 0.05
LISTEN_WINDOW = 0.5
"""Seconds of the newest audio the voice detector judges at a time."""
LISTEN_WINDOW_BYTES = int(LISTEN_WINDOW * SAMPLE_RATE) * 2


class AnswerListener:
    """Hears the answer to the open-mic Question just spoken, then hands it on."""

    def __init__(  # noqa: PLR0913  # each is one seam, keyword-only
        self,
        engine: Engine,
        settings: SettingsStore,
        agents: AgentStore,
        mic: Mic,
        *,
        dictating: Callable[[], bool],
        clean: Callable[[str], str],
        answer: Callable[[Question, str], Awaitable[None]],
    ) -> None:
        """Listen on `mic` with `engine`, as `settings` say, for `agents`' Questions.

        `dictating()` says whether a hand Dictation holds the mic. `clean` tidies the
        transcribed words; `answer` delivers them as the Question's answer.
        """
        self._engine = engine
        self._settings = settings
        self._agents = agents
        self._mic = mic
        self._dictating = dictating
        self._clean = clean
        self._answer = answer
        self.listening: str | None = None
        """The ID of the open-mic Question whose answer the mic is listening for."""

    def give_up_the_mic(self) -> None:
        """A dictation key takes the mic: stop listening; the Question stays pending."""
        self.listening = None

    async def listen(self, spoken: Utterance) -> None:
        """Hear the answer to the open-mic Question just spoken, then deliver it.

        Ends with the answer after `answer_silence_seconds` of quiet; closes with the
        Question still pending when nobody speaks for `open_mic_silence_seconds` (0:
        never) or a dictation key takes the mic.
        """
        question = next(
            (q for q in self._agents.pending_questions() if q.id == spoken.question_id),
            None,
        )
        if question is None or self._dictating():
            return
        engine = self._engine
        try:
            self._mic.open()
        except ProtocolError as error:
            engine.display.notice(error.message)
            return
        self.listening = question.id
        engine.audio_in.start()
        engine.display.indicator(True)
        engine.display.play(Cue.START)
        try:
            audio = await self._hear_answer(question.id)
        finally:
            if self.listening == question.id:  # ended here, not taken by a key
                self.listening = None
                engine.audio_in.stop()
                engine.display.indicator(False)
        if audio is None:
            return  # nobody spoke, or a key took the mic: the Question stays pending
        text = await self._transcribe(audio)
        if not text:
            engine.display.notice("vox heard nothing; the Question is still open")
            return
        await self._answer(question, text)

    async def _hear_answer(self, question_id: str) -> bytes | None:
        """What the mic hears until the answer ends; None if it never came."""
        engine, loop = self._engine, asyncio.get_running_loop()
        audio = bytearray()
        began = last_speech = loop.time()
        heard = False
        while self.listening == question_id:
            await asyncio.sleep(LISTEN_POLL_SECONDS)
            settings = self._settings.current.questions
            audio += engine.audio_in.read()
            tail = bytes(audio[-LISTEN_WINDOW_BYTES:])
            speaking = bool(tail) and await asyncio.to_thread(
                engine.voice_detector.has_speech, tail
            )
            if self.listening != question_id:
                return None
            now = loop.time()
            if speaking:
                heard, last_speech = True, now
            elif heard:
                # The window still holds the last half second of speech.
                if now - last_speech >= max(
                    0.0, settings.answer_silence_seconds - LISTEN_WINDOW
                ):
                    return bytes(audio)
            elif settings.open_mic_silence_seconds and (
                now - began >= settings.open_mic_silence_seconds
            ):
                engine.display.notice("Nobody answered; the Question is still open")
                return None
        return None

    async def _transcribe(self, audio: bytes) -> str:
        """The cleaned text spoken in `audio`; empty if nobody spoke."""
        engine = self._engine
        speech = await asyncio.to_thread(engine.voice_detector.speech_only, audio)
        if not speech:
            return ""
        text = await asyncio.to_thread(engine.speech_to_text.transcribe, speech)
        return self._clean(text)
