"""The Daemon: one per person, runs the Engine and answers Surfaces.

Add an operation with `@operation("name", reply=SomeReply)` on a handler
`async def handler(daemon: Daemon, args: dict[str, Any]) -> SomeReply`; raise
`ProtocolError(kind)` to refuse. The registry also drives schema generation and the
CLI/MCP twins, so a new operation touches nothing in this file's core.
"""

import asyncio
import concurrent.futures
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version
from os import getpid
from pathlib import Path
from typing import Any, TypeVar
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from vox import logs, updates, voices
from vox.agents import Agent, AgentStore, Question
from vox.cleanup import WORD_LIST_FILE, read_word_list
from vox.cleanup import clean as clean_text
from vox.connection import AlreadyListeningError, Endpoint
from vox.engine import (
    SAMPLE_RATE,
    AccessibilityPermissionError,
    Cue,
    Engine,
    HarnessAdapter,
    MicLostError,
    MicPermissionError,
    SpeechError,
)
from vox.hotkeys import (
    Action,
    AgentKeysDown,
    Begin,
    Cancel,
    Finish,
    HotkeyMachine,
    Mode,
    Pick,
    parse_chord,
)
from vox.mute import MuteState
from vox.protocol import (
    AskArgs,
    AskReply,
    CancelArgs,
    CancelReply,
    ConfigGetReply,
    ConfigListReply,
    ConfigSetReply,
    DaemonInfo,
    Delivery,
    ErrorKind,
    InboxArgs,
    InboxMessage,
    InboxReply,
    MessageKind,
    MuteReply,
    PendingQuestion,
    ProtocolError,
    RegisterArgs,
    RegisterReply,
    RenameArgs,
    RenameReply,
    Reply,
    Request,
    SayArgs,
    SayReply,
    StartReply,
    StatusReply,
    StopReply,
    TextReply,
    UnregisterArgs,
    UnregisterReply,
)
from vox.router import Look, Router
from vox.settings import (
    AGENT_PREFIX,
    ChangeEvent,
    SettingsError,
    SettingsStore,
    default_path,
)
from vox.speaker import Speaker, Utterance

logger = logging.getLogger("vox.daemon")

HEARING_POLL_SECONDS = 0.01
DELIVERY_GRACE_SECONDS = 10.0
"""How long shutdown waits for a Dictation being delivered before closing the mic."""


class DaemonAlreadyRunningError(Exception):
    """A Daemon is already running for this person."""


T = TypeVar("T")

LISTEN_POLL_SECONDS = 0.05
LISTEN_WINDOW = 0.5
"""Seconds of the newest audio the voice detector judges at a time."""
LISTEN_WINDOW_BYTES = int(LISTEN_WINDOW * SAMPLE_RATE) * 2

Handler = Callable[["Daemon", Any], Awaitable[Reply]]


@dataclass(frozen=True)
class Operation:
    """One registered operation: its name, handler and reply model."""

    name: str
    handler: Handler
    reply: type[Reply]
    args: type[BaseModel] | None = None
    """The arguments' model: validated before the handler runs, which then receives
    an instance (not a dict), and offered to MCP clients as the tool's input schema."""
    mcp: bool = True
    """Whether agents may call it through MCP; False for what only the person may do."""


OPERATIONS: dict[str, Operation] = {}


def operation(
    name: str,
    reply: type[Reply],
    args: type[BaseModel] | None = None,
    *,
    mcp: bool = True,
) -> Callable[[Handler], Handler]:
    """Register `handler` as the operation `name`, replying with `reply`.

    With `args`, the request's arguments are validated against that model and the
    handler gets the instance; without it the handler gets the raw dict. With
    `mcp=False` the operation is left out of the MCP Surface: only the person may call it.
    """

    def register(handler: Handler) -> Handler:
        OPERATIONS[name] = Operation(
            name=name, handler=handler, reply=reply, args=args, mcp=mcp
        )
        return handler

    return register


class Daemon:
    """Owns the Engine and the local connection."""

    def __init__(  # noqa: PLR0913  # each is one independent seam, keyword-only past the first four
        self,
        engine: Engine,
        endpoint: Endpoint,
        settings: SettingsStore | None = None,
        poll_seconds: float = 0.5,
        home: Path | None = None,
        *,
        fetch_latest: updates.Fetch | None = None,
        log_directory: Path | None = None,
    ) -> None:
        """Build a Daemon on `engine`, to listen at `endpoint`.

        `settings` is the live settings other code reads (`daemon.settings.current`)
        and subscribes to; by default the person's file at the OS config path. The
        file is checked for hand edits every `poll_seconds`. Agents and their Inboxes
        are kept in `home` (default: the folder holding the endpoint).

        `fetch_latest` asks where the newest vox is, for the daily update check; none
        means the check never goes online. Logs go to `log_directory`, by default the
        OS log folder.
        """
        self.engine = engine
        self.endpoint = endpoint
        self.settings = settings or SettingsStore(default_path())
        self.poll_seconds = poll_seconds
        self.fetch_latest = fetch_latest
        self.log_directory = log_directory or logs.log_dir()
        self.update_available: str | None = None
        """A newer released version of vox, if the update check found one."""
        self._update_state = updates.UpdateState(endpoint.path.parent)
        self.started_at: datetime = engine.clock.now()
        self._stop: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.dictation_id: str | None = None
        """The ID of the hand Dictation running now, if any."""
        self.last_text = ""
        """The text of the last Dictation."""
        self._mic_open = False
        self._indicator_up = False
        """Whether the on-screen "listening" is up (real audio has arrived)."""
        self._watching: asyncio.Task[None] | None = None
        self._deliveries = 0
        """Dictations being delivered now: the mic closes only after they finish."""
        self._listening: str | None = None
        """The ID of the open-mic Question whose answer the mic is listening for."""
        self.agents = AgentStore((home or endpoint.path.parent) / "agents.sqlite3")
        """Registered agents and their Inboxes."""
        self.mute = MuteState(home or endpoint.path.parent)
        """Whether every agent is silenced; state kept across restarts, not a setting."""
        self.speaker = Speaker(
            engine.speech_out,
            voice=self._voice,
            dictating=lambda: self.dictation_id is not None,
            mic_off=self._close_mic,
            mic_on=self._reopen_mic,
            on_error=self._speech_failed,
            order=lambda: self.settings.current.speaking.order,
            focused=self._focused_agent,
            on_start=self._started_speaking,
            on_end=self._stopped_speaking,
            listen=self._listen_for_answer,
        )
        """Speaks what agents say, one reply at a time."""
        self._waiters: dict[str, set[asyncio.Event]] = {}
        self._closing = False
        self.router = Router(engine, self.agents, self.settings)
        """Who the agent keys send words to."""
        self._look: Look | None = None
        self.settings.subscribe(self._announce_agent_change)
        self.settings.subscribe(self._voice_changed)
        self._keys = self._key_machine()
        self._key_queue: asyncio.Queue[tuple[str, bool]] | None = None

    def _key_machine(self) -> HotkeyMachine:
        keys = self.settings.current.keys
        return HotkeyMachine(
            paste=parse_chord(keys.paste),
            paste_and_enter=parse_chord(keys.paste_and_enter),
            agent=parse_chord(keys.agent),
            toggle=parse_chord(keys.toggle),
            number_keys=keys.number_keys,
        )

    def begin_dictation(self) -> str:
        """Start a Dictation: mic kept, indicator shown, start sound played.

        A key press is Barge-in: it silences a Voice reply at once and takes the mic
        from an open-mic Question, which stays pending.
        """
        if self.dictation_id:
            raise ProtocolError(ErrorKind.MIC_BUSY)
        self.speaker.cut()  # first: silence is the only thing the person waits on
        self._listening = None
        self.open_mic()
        self._start_capture()
        dictation_id = self.dictation_id = uuid4().hex[:8]
        if self.engine.audio_in.hearing() or self._loop is None:
            self._show_listening()
        else:
            self._watching = asyncio.create_task(self._show_when_heard(dictation_id))
        return dictation_id

    def _start_capture(self) -> None:
        """Start keeping audio; a mic lost to sleep or a device change is reopened."""
        audio_in = self.engine.audio_in
        try:
            audio_in.start()
        except MicLostError:
            logger.info("mic lost; reopening the audio system")
            try:
                audio_in.recover()
            except MicPermissionError as error:
                raise ProtocolError(ErrorKind.MIC_PERMISSION_NEEDED) from error
            audio_in.start()

    def _hide_listening(self) -> None:
        if self._indicator_up:
            self._indicator_up = False
            self.engine.display.indicator(False)

    def _show_listening(self) -> None:
        self._indicator_up = True
        self.engine.display.indicator(True)
        self.engine.display.play(Cue.START)

    async def _show_when_heard(self, dictation_id: str) -> None:
        """Show "listening" once real audio arrives, if the Dictation still runs."""
        while self.dictation_id == dictation_id:
            if self.engine.audio_in.hearing():
                self._show_listening()
                return
            await asyncio.sleep(HEARING_POLL_SECONDS)

    def cancel_dictation(self) -> None:
        """Drop the running Dictation and what it heard."""
        self.dictation_id = None
        self._put_down_look()
        self.engine.audio_in.stop()
        self._hide_listening()
        while self.engine.audio_in.read():
            pass

    async def end_dictation(self) -> tuple[str, str]:
        """End the running Dictation: its ID and what was said."""
        dictation_id = self.dictation_id
        if dictation_id is None:
            raise ProtocolError(ErrorKind.INVALID_REQUEST, "No Dictation is running.")
        engine = self.engine
        began = engine.clock.now()
        self._deliveries += 1
        try:
            return await self._capture_ended(dictation_id, began)
        finally:
            self._deliveries -= 1

    async def _capture_ended(
        self, dictation_id: str, began: datetime
    ) -> tuple[str, str]:
        engine = self.engine
        # A Bluetooth mic still delivers its last words after the key is up.
        if delay := engine.audio_in.delivery_delay():
            await asyncio.sleep(delay)
        engine.audio_in.stop()
        self.dictation_id = None
        self._hide_listening()  # the mic is no longer listening
        chunks = []
        while chunk := engine.audio_in.read():
            chunks.append(chunk)
        audio = await asyncio.to_thread(
            engine.voice_detector.speech_only, b"".join(chunks)
        )
        text = (
            await asyncio.to_thread(engine.speech_to_text.transcribe, audio)
            if audio
            else ""
        )
        text = self.clean(text)
        self.last_text = text
        took_ms = int((engine.clock.now() - began).total_seconds() * 1000)
        logger.info(
            "dictation %s ended: %d ms of speech, %d characters, took %d ms",
            dictation_id,
            len(audio) * 1000 // (SAMPLE_RATE * 2),
            len(text),
            took_ms,
        )
        logs.debug_text(logger, f"dictation {dictation_id} text", text)
        return dictation_id, text

    # --- hotkeys -------------------------------------------------------------

    def _on_key(self, key: str, down: bool) -> None:
        """Called by the Engine's hotkeys, from any thread."""
        if self._loop and self._key_queue is not None:
            self._loop.call_soon_threadsafe(self._key_queue.put_nowait, (key, down))

    def _start_hotkeys(self) -> None:
        try:
            self.engine.hotkeys.listen(self._on_key)
        except AccessibilityPermissionError:
            message = ProtocolError(ErrorKind.ACCESSIBILITY_PERMISSION_NEEDED).message
            self.engine.display.notice(message, seconds=10)
            self.engine.display.notify("vox", message)

    def _keys_changed(self, event: ChangeEvent) -> None:
        if event.key.startswith("keys."):
            self._keys = self._key_machine()

    async def _run_keys(self, queue: "asyncio.Queue[tuple[str, bool]]") -> None:
        """Act on key events one at a time, in the order they came."""
        while True:
            key, down = await queue.get()
            for action in self._keys.feed(key, down):
                try:
                    await self._act(action)
                except ProtocolError as error:
                    self._keys.aborted()
                    self.engine.display.notice(error.message)
                except Exception as error:
                    self.engine.display.notice(f"vox: {error}")

    async def _act(self, action: Action) -> None:
        match action:
            case Begin():
                self.begin_dictation()
            case Cancel():
                self.cancel_dictation()
            case AgentKeysDown():
                await self._note_focus()
            case Pick(number=number):
                self._pick(number)
            case Finish(mode=Mode.AGENT):
                await self._send_by_keys()
            case Finish(mode=mode):
                self._deliveries += 1  # the mic stays open until the paste is out
                try:
                    _, text = await self.end_dictation()
                    if not text:
                        self.engine.display.notice("vox heard nothing")
                        return
                    enter = mode is Mode.PASTE_AND_ENTER
                    await asyncio.to_thread(self.engine.paste.paste, text, enter=enter)
                finally:
                    self._deliveries -= 1

    # --- routing -------------------------------------------------------------

    def note_spoke(self, agent_id: str, kind: str, *, speaking: bool = False) -> None:
        """Record that vox spoke a Question or update for the agent (see `Router`)."""
        self.router.note_spoke(agent_id, kind, speaking=speaking)

    def _focused_agent(self) -> str | None:
        return self.router.focused_agent()

    def _started_speaking(self, utterance: Utterance) -> None:
        """Show who is speaking and keep the routing window open while they do."""
        agent = self.agents.get(utterance.agent_id)
        if agent:
            self.engine.display.notice(f"{agent.name}: {utterance.kind}")
        self.note_spoke(utterance.agent_id, utterance.kind, speaking=True)

    def _stopped_speaking(self, utterance: Utterance) -> None:
        self.note_spoke(utterance.agent_id, utterance.kind)

    async def _listen_for_answer(self, spoken: Utterance) -> None:
        """Hear the answer to the open-mic Question just spoken, then deliver it.

        Ends with the answer after `answer_silence_seconds` of quiet; closes with the
        Question still pending when nobody speaks for `open_mic_silence_seconds` (0:
        never) or a dictation key takes the mic.
        """
        question = next(
            (q for q in self.agents.pending_questions() if q.id == spoken.question_id),
            None,
        )
        if question is None or self.dictation_id:
            return
        try:
            self.open_mic()
        except ProtocolError as error:
            self.engine.display.notice(error.message)
            return
        engine = self.engine
        self._listening = question.id
        engine.audio_in.start()
        engine.display.indicator(True)
        engine.display.play(Cue.START)
        try:
            audio = await self._hear_answer(question.id)
        finally:
            if self._listening == question.id:  # ended here, not taken by a key
                self._listening = None
                engine.audio_in.stop()
                engine.display.indicator(False)
        if audio is None:
            return  # nobody spoke, or a key took the mic: the Question stays pending
        text = await self._transcribe(audio)
        if not text:
            engine.display.notice("vox heard nothing; the Question is still open")
            return
        await self.answer_question(question, text)

    async def _hear_answer(self, question_id: str) -> bytes | None:
        """What the mic hears until the answer ends; None if it never came."""
        engine, loop = self.engine, asyncio.get_running_loop()
        audio = bytearray()
        began = last_speech = loop.time()
        heard = False
        while self._listening == question_id:
            await asyncio.sleep(LISTEN_POLL_SECONDS)
            settings = self.settings.current.questions
            audio += engine.audio_in.read()
            tail = bytes(audio[-LISTEN_WINDOW_BYTES:])
            speaking = bool(tail) and await asyncio.to_thread(
                engine.voice_detector.has_speech, tail
            )
            if self._listening != question_id:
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
        speech = await asyncio.to_thread(self.engine.voice_detector.speech_only, audio)
        if not speech:
            return ""
        text = await asyncio.to_thread(self.engine.speech_to_text.transcribe, speech)
        return self.clean(text)

    def _asking(self) -> dict[str, str]:
        """Each agent with a Question waiting, to the text of its oldest."""
        asking: dict[str, str] = {}
        for question in self.agents.pending_questions():
            asking.setdefault(question.agent_id, question.text)
        return asking

    async def _note_focus(self) -> None:
        """The agent keys went down: note who is in focus and show where words would go."""
        if self.dictation_id is None:
            return
        self._look = await asyncio.to_thread(self.router.look)
        self._show_label()

    def _show_label(self) -> None:
        if self._look:
            text, detail = self.router.describe(self._look, self._asking())
            self.engine.display.label(text, detail or None)

    def _pick(self, number: int) -> None:
        if self._look is None:
            return
        if self.router.pick(self._look, number) is None:
            self.engine.display.notice(f"no agent has number {number}")
            return
        self._show_label()

    def _put_down_look(self) -> None:
        if self._look is not None:
            self._look = None
            self.engine.display.label(None)

    async def _send_by_keys(self) -> None:
        """The agent keys came up: send the words where the routing rules say."""
        look = self._look
        if look is None:  # the keys came up before focus could be read
            look = await asyncio.to_thread(self.router.look)
            self._look = look
        if look.picked and self.router.has_unsent():
            self.cancel_dictation()  # a number for words already kept: no new speech
            kept = self.router.take_unsent()
            agent = self.agents.get(look.picked)
            if kept and agent:
                await self._deliver(agent, kept, focused=look.focused)
            return
        _, text = await self.end_dictation()
        self._put_down_look()
        if not text:
            self.engine.display.notice("vox heard nothing")
            return
        named, rest = self.router.called(look, text)
        target = self.router.target(look, set(self._asking()), named)
        said = text
        if target.agent in named:  # the name was a call: it is not part of the words
            said = rest or self.router.take_unsent() or text
        if target.agent is None:
            self.router.keep(said)
            self.engine.display.label(
                "→ who? say a name or press a number",
                "   ".join(f"{n} {a.name}" for n, a in enumerate(target.choices, 1)),
            )
            return
        await self._deliver(target.agent, said, focused=look.focused)

    def _answers_aloud(self, agent: Agent, focused: str | None) -> bool:
        """Whether a spoken message to `agent` asks for a spoken answer."""
        speaking = self.settings.current.speaking
        return (
            speaking.enabled
            and speaking.unfocused_answer_aloud
            and not self.mute.muted
            and focused != agent.id
        )

    async def _deliver(
        self, agent: Agent, text: str, *, focused: str | None = None
    ) -> None:
        """Give the words to `agent`: as the answer to its oldest Question, else a message.

        `focused` is who was in focus when the keys went down: a message to any other
        agent asks for an answer said aloud.
        """
        self.router.last = agent.id
        question = next(
            (q for q in self.agents.pending_questions() if q.agent_id == agent.id), None
        )
        if question:
            await self.answer_question(question, text)
        else:
            await self.post(
                agent.id,
                "message",
                text,
                reply_aloud=self._answers_aloud(agent, focused),
            )
        self.engine.display.notice(f"→ {agent.name}")

    async def answer_question(self, question: Question, text: str) -> None:
        """Deliver `text` to the agent that asked, as the answer."""
        if self.agents.close_question(question.id, "answered"):
            await self.post(question.agent_id, "answer", text, question.id)
            self.show_next_question()

    def show_next_question(self) -> None:
        """Notify the oldest Question still waiting, if any."""
        pending = self.agents.pending_questions()
        if pending:
            self.notify_question(pending[0])

    def notify_question(self, question: Question) -> None:
        """Show the Question as a notification saying which keys answer it."""
        agent = self.agents.get(question.agent_id)
        name = agent.name if agent else "An agent"
        keys = self.settings.current.keys.agent.replace("_", " ").replace("+", " + ")
        self.engine.display.notify(
            f"{name} asks", f"{question.text}\nAnswer: hold {keys}."
        )

    async def expire_questions(self) -> None:
        """Turn every Question past its timeout into an `expired` message."""
        now = self.engine.clock.now()
        for question in self.agents.pending_questions():
            due = question.expires_at is not None and question.expires_at <= now
            if due and self.agents.close_question(question.id, "expired"):
                await self.post(
                    question.agent_id,
                    "expired",
                    f"No answer to: {question.text}",
                    question.id,
                )
                self.show_next_question()

    async def _watch_questions(self) -> None:
        while True:
            await asyncio.sleep(1)
            await self.expire_questions()

    def pending_question_list(self) -> list[PendingQuestion]:
        """Waiting Questions with their agents' names, oldest first."""
        listed = []
        for question in self.agents.pending_questions():
            agent = self.agents.get(question.agent_id)
            listed.append(
                PendingQuestion(
                    id=question.id,
                    agent_id=question.agent_id,
                    agent=agent.name if agent else "",
                    text=question.text,
                    time=question.time,
                    expires_at=question.expires_at,
                )
            )
        return listed

    def require_agents_allowed(self) -> None:
        """Refuse an agent's call until the person has allowed agents."""
        if not self.settings.current.daemon.agents_allowed:
            raise ProtocolError(ErrorKind.AGENTS_NOT_ALLOWED)

    def forget_expired(self) -> None:
        """Delete messages and closed sessions older than the `[inbox]` lifetime."""
        self.agents.purge(
            self.engine.clock.now(), self.settings.current.inbox.message_lifetime_days
        )

    def agent_for(self, agent_id: str) -> Agent:
        """The registered agent `agent_id`, after forgetting what outlived its time."""
        self.forget_expired()
        agent = self.agents.get(agent_id)
        if agent is None:
            raise ProtocolError(ErrorKind.UNKNOWN_AGENT)
        return agent

    def adapter_for(self, agent: Agent) -> HarnessAdapter | None:
        """The switched-on Harness adapter serving `agent`'s harness, if any.

        Matching the harness's name is the one place a name is read; everything the
        core does with an adapter goes by its flags.
        """
        return next(
            (
                adapter
                for adapter in self.engine.harnesses
                if adapter.name == agent.harness
                and self.settings.current.adapters.is_enabled(adapter.name)
            ),
            None,
        )

    async def post(
        self,
        agent_id: str,
        kind: MessageKind,
        text: str,
        question_id: str | None = None,
        *,
        reply_aloud: bool = False,
    ) -> InboxMessage:
        """Put a message in an agent's Inbox and push it if its harness takes pushes.

        A pull-style adapter (`wait_only`) is never pushed to: the session reads the
        message with the waiting call. A push the harness refuses leaves the message
        there too.
        """
        agent = self.agent_for(agent_id)
        now = self.engine.clock.now()
        message = self.agents.add_message(
            agent_id, kind, text, question_id, now, reply_aloud=reply_aloud
        )
        adapter = self.adapter_for(agent)
        if adapter and not adapter.wait_only:
            try:
                taken = await asyncio.to_thread(adapter.deliver, agent, message)
            except Exception:  # an adapter's failure must not lose the message
                logger.exception("adapter %s failed to deliver", adapter.name)
                taken = False
            if taken:
                self.agents.mark_delivered([message.id], now)
        self._wake(agent_id)
        return message

    def submit(self, work: Coroutine[Any, Any, T]) -> concurrent.futures.Future[T]:
        """Run `work` on the Daemon's loop from another thread (a hotkey, a test)."""
        if self._loop is None:  # pragma: no cover
            raise RuntimeError("the Daemon is not serving")
        return asyncio.run_coroutine_threadsafe(work, self._loop)

    async def read_inbox(
        self, agent_id: str, *, wait: bool, timeout: float | None, include_read: bool
    ) -> list[InboxMessage]:
        """The agent's messages, marked delivered; with `wait`, held for one to come.

        Returns `[]` when the wait runs out (default: the `[inbox]` setting) or the
        Daemon stops. `include_read` returns delivered messages too, without waiting
        if there are any.
        """
        self.agent_for(agent_id)
        await self.expire_questions()
        seconds = (
            self.settings.current.inbox.waiting_call_seconds
            if timeout is None
            else timeout
        )
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while True:
            messages = self.agents.messages(agent_id, include_read=include_read)
            if messages:
                self.agents.mark_delivered(
                    [m.id for m in messages], self.engine.clock.now()
                )
                return messages
            remaining = deadline - loop.time()
            if not wait or remaining <= 0 or self._closing:
                return []
            arrived = asyncio.Event()
            self._waiters.setdefault(agent_id, set()).add(arrived)
            try:
                await asyncio.wait_for(arrived.wait(), remaining)
            except TimeoutError:
                pass
            finally:
                self._waiters[agent_id].discard(arrived)

    def _wake(self, agent_id: str | None = None) -> None:
        """Wake the waiting calls of one agent, or of all."""
        targets = [agent_id] if agent_id else list(self._waiters)
        for target in targets:
            for event in self._waiters.get(target, ()):
                event.set()

    def _announce_agent_change(self, event: ChangeEvent) -> None:
        """Show the person a setting an agent changed; nothing is spoken."""
        if event.who.startswith(AGENT_PREFIX):
            agent = event.who.removeprefix(AGENT_PREFIX)
            name = event.key.partition(".")[2]
            self.engine.display.notice(f"{agent} set {name} → {event.new}")

    def _voice(self) -> str:
        """The voice the `[speaking]` settings name, as the speech program takes it."""
        speaking = self.settings.current.speaking
        try:
            return voices.choose(speaking.voice, speaking.voice_file).spec
        except voices.VoiceError as error:
            raise SpeechError(str(error)) from error

    def _speech_failed(self, why: str) -> None:
        self.engine.display.notice(f"vox could not speak: {why}")

    def _close_mic(self) -> None:
        """Close the mic while vox speaks, so there is no echo to cancel."""
        if self._mic_open:
            self.engine.audio_in.close()
            self._mic_open = False

    def _reopen_mic(self) -> None:
        with contextlib.suppress(ProtocolError):  # a Dictation retries the permission
            self.open_mic()

    def _prepare_voice(self) -> None:
        """Get the voice ready in the background; a failure is a notice, not a crash."""
        try:
            self.speaker.prepare()
        except SpeechError as error:
            logger.warning("speech not ready: %s", error)
            self._speech_failed(str(error))

    async def _run_speech(self) -> None:
        """Get the voice ready, then speak what agents send until cancelled."""
        if self.settings.current.speaking.enabled:
            await asyncio.to_thread(self._prepare_voice)
        await self.speaker.run()

    def _voice_changed(self, event: ChangeEvent) -> None:
        if event.key in ("speaking.voice", "speaking.voice_file") and self._loop:
            self.submit(asyncio.to_thread(self._prepare_voice))

    def open_mic(self) -> None:
        """Open the mic if it is not open; raises ProtocolError without permission."""
        if self._mic_open:
            return
        try:
            self.engine.audio_in.open()
        except MicPermissionError as error:
            raise ProtocolError(ErrorKind.MIC_PERMISSION_NEEDED) from error
        self._mic_open = True

    def clean(self, text: str) -> str:
        """`text` cleaned up as the `[engine]` settings say (read fresh each time)."""
        engine = self.settings.current.engine
        words: list[str] = []
        if engine.word_list:
            path = (
                Path(engine.word_list_path)
                if engine.word_list_path
                else self.settings.path.parent / WORD_LIST_FILE
            )
            words = read_word_list(path)
        return clean_text(text, words=words, fillers=engine.filler_cleanup)

    async def serve(self, on_ready: Callable[[], None] | None = None) -> None:
        """Listen until `stop()`; raises DaemonAlreadyRunningError if one is up."""
        try:
            server = await self.endpoint.listen(self._handle)
        except AlreadyListeningError as error:
            self.agents.close()
            raise DaemonAlreadyRunningError from error
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        self.started_at = self.engine.clock.now()
        log = logs.attach(self.log_directory, self.settings.current.daemon.log_level)
        unsubscribe = self.settings.subscribe(
            lambda event: (
                log.set_level(event.new) if event.key == "daemon.log_level" else None
            )
        )
        logger.info("daemon started (vox %s)", version("vox-core"))
        watcher = asyncio.create_task(self._watch_settings())
        self._key_queue = asyncio.Queue()
        keys_task = asyncio.create_task(self._run_keys(self._key_queue))
        unsubscribe_keys = self.settings.subscribe(self._keys_changed)
        updater = asyncio.create_task(self._watch_updates())
        speaking = asyncio.create_task(self._run_speech())
        questions_task = asyncio.create_task(self._watch_questions())
        try:
            await asyncio.to_thread(self.engine.voice_detector.prepare)
            await asyncio.to_thread(self.engine.speech_to_text.prepare)
            # A Dictation retries, so granting the permission later works.
            with contextlib.suppress(ProtocolError):
                self.open_mic()
            self._start_hotkeys()
            if on_ready:
                on_ready()
            await self._stop.wait()
        finally:
            unsubscribe_keys()
            speaking.cancel()
            await asyncio.to_thread(self.engine.speech_out.close)
            self.engine.hotkeys.stop()
            await self._finish_deliveries()
            watcher.cancel()
            keys_task.cancel()
            self.engine.display.close()
            updater.cancel()
            questions_task.cancel()
            server.close()
            await server.wait_closed()
            self.endpoint.cleanup()
            if self._mic_open:
                self.engine.audio_in.close()
            self.agents.close()
            logger.info("daemon stopped")
            unsubscribe()
            log.close()

    async def _finish_deliveries(self) -> None:
        """Let a Dictation being delivered finish before the mic closes."""
        waited = 0.0
        while self._deliveries and waited < DELIVERY_GRACE_SECONDS:
            await asyncio.sleep(HEARING_POLL_SECONDS)
            waited += HEARING_POLL_SECONDS

    async def _watch_updates(self) -> None:
        while True:
            await self.check_for_update_if_due()
            await asyncio.sleep(3600)

    async def check_for_update_if_due(self) -> None:
        """Ask for the newest vox if the check is on and a day has passed.

        Sends the vox version and the OS, nothing else. A failed check is retried the
        next day.
        """
        if (
            self.fetch_latest is None
            or not self.settings.current.daemon.check_for_updates
        ):
            return
        now = self.engine.clock.now()
        checked, latest = self._update_state.load()
        if checked is None or now - checked >= updates.INTERVAL:
            try:
                latest = await asyncio.to_thread(
                    self.fetch_latest, version("vox-core"), updates.os_name()
                )
            except (OSError, ValueError, KeyError):
                logger.info("update check failed")
            else:
                logger.info("update check done, latest is %s", latest)
            with contextlib.suppress(OSError):
                self._update_state.save(now, latest)
        current = version("vox-core")
        self.update_available = (
            latest if latest and updates.newer(latest, current) else None
        )

    async def _watch_settings(self) -> None:
        while True:
            await asyncio.sleep(self.poll_seconds)
            self.settings.reload_if_changed()

    def stop(self) -> None:
        """Ask `serve` to return; safe from any thread."""
        if self._loop and self._stop:
            self._loop.call_soon_threadsafe(self._begin_stop)

    def _begin_stop(self) -> None:
        self._closing = True
        self._wake()  # waiting calls return empty so the server can close
        if self._stop:
            self._stop.set()

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            line = await reader.readline()
            writer.write(await self.dispatch(line) + b"\n")
            await writer.drain()
        finally:
            writer.close()

    async def dispatch(self, line: bytes) -> bytes:
        """Turn one request line into one reply line."""
        try:
            reply = await self._run(line)
            return reply.model_dump_json().encode()
        except ProtocolError as error:
            logger.warning("refused: %s", error.kind)
            return error.reply().model_dump_json().encode()
        except Exception as error:  # a crash: written locally, the Daemon lives on
            logs.write_crash(self.log_directory, error, self.engine.clock.now())
            return (
                ProtocolError(ErrorKind.INTERNAL_ERROR)
                .reply()
                .model_dump_json()
                .encode()
            )

    async def _run(self, line: bytes) -> Reply:
        try:
            request = Request.model_validate(json.loads(line))
        except (ValueError, ValidationError) as error:
            raise ProtocolError(
                ErrorKind.INVALID_REQUEST, "Not a valid request line."
            ) from error
        spec = OPERATIONS.get(request.op)
        if spec is None:
            raise ProtocolError(
                ErrorKind.INVALID_REQUEST, f"No operation named `{request.op}`."
            )
        if spec.args is None:
            return await spec.handler(self, request.args)
        try:
            parsed = spec.args.model_validate(request.args)
        except ValidationError as error:
            first = error.errors()[0]
            where = ".".join(str(part) for part in first["loc"]) or "arguments"
            raise ProtocolError(
                ErrorKind.INVALID_REQUEST, f"`{where}`: {first['msg']}."
            ) from error
        return await spec.handler(self, parsed)


@operation("status", reply=StatusReply)
async def status(daemon: Daemon, args: dict[str, Any]) -> StatusReply:  # noqa: ARG001
    """The Daemon's state."""
    daemon.settings.reload_if_changed()
    await daemon.expire_questions()
    questions = daemon.pending_question_list()
    uptime = daemon.engine.clock.now() - daemon.started_at
    return StatusReply(
        daemon=DaemonInfo(version=version("vox-core"), pid=getpid()),
        uptime_seconds=int(uptime.total_seconds()),
        mic="recording" if daemon.dictation_id else "idle",
        muted=daemon.mute.muted,
        pending_questions=len(questions),
        questions=questions,
        settings_error=daemon.settings.error,
        settings_warnings=daemon.settings.warnings,
        update_available=daemon.update_available,
    )


def _refuse(error: SettingsError) -> ProtocolError:
    return ProtocolError(ErrorKind(error.kind), error.message)


AGENT_ACCESS_KEY = "daemon.agents_allowed"


def _config_asker(daemon: Daemon, args: dict[str, Any]) -> str:
    """Who asked; an agent asking is refused while the person has not allowed agents."""
    who = args.get("who", "cli")
    if isinstance(who, str) and who.startswith(AGENT_PREFIX):
        daemon.require_agents_allowed()
    return who if isinstance(who, str) else "cli"


def _key(args: dict[str, Any]) -> str:
    key = args.get("key")
    if not isinstance(key, str):
        raise ProtocolError(ErrorKind.INVALID_REQUEST, "`key` is required.")
    return key


@operation("config_list", reply=ConfigListReply)
async def config_list(daemon: Daemon, args: dict[str, Any]) -> ConfigListReply:
    """Every setting."""
    _config_asker(daemon, args)
    store = daemon.settings
    store.reload_if_changed()  # a hand edit just made is seen before we answer
    return ConfigListReply(
        path=str(store.path),
        settings=store.flat(),
        restart_only=store.restart_only_keys(),
        pending_restart=store.pending_restart(),
        warnings=store.warnings,
        error=store.error,
    )


@operation("config_get", reply=ConfigGetReply)
async def config_get(daemon: Daemon, args: dict[str, Any]) -> ConfigGetReply:
    """One setting."""
    _config_asker(daemon, args)
    store, key = daemon.settings, _key(args)
    try:
        value = store.get(key)
    except SettingsError as error:
        raise _refuse(error) from error
    return ConfigGetReply(
        key=key,
        value=value,
        restart_only=store.restart_only(key),
        pending_restart=key in store.pending_restart(),
    )


@operation("config_set", reply=ConfigSetReply)
async def config_set(daemon: Daemon, args: dict[str, Any]) -> ConfigSetReply:
    """Change one setting; `who` names the person, CLI or agent that asked."""
    store, key = daemon.settings, _key(args)
    who = args.get("who", "cli")
    if "value" not in args or not isinstance(who, str):
        raise ProtocolError(ErrorKind.INVALID_REQUEST, "`value` is required.")
    if _config_asker(daemon, args).startswith(AGENT_PREFIX) and key == AGENT_ACCESS_KEY:
        raise ProtocolError(
            ErrorKind.AGENTS_NOT_ALLOWED, f"Only the person can change `{key}`."
        )
    try:
        store.set(key, args["value"], who=who)
    except SettingsError as error:
        raise _refuse(error) from error
    restart_only = store.restart_only(key)
    message = "takes effect on restart" if restart_only else None
    if key == "daemon.log_level" and args["value"] == "debug":
        message = logs.DEBUG_WARNING
    return ConfigSetReply(
        key=key, value=store.get(key), restart_only=restart_only, message=message
    )


@operation("start", reply=StartReply)
async def start(daemon: Daemon, args: dict[str, Any]) -> StartReply:  # noqa: ARG001
    """Begin a hand Dictation."""
    dictation_id = daemon.begin_dictation()
    logger.info("dictation %s started", dictation_id)
    return StartReply(dictation_id=dictation_id)


@operation("stop", reply=StopReply)
async def stop(daemon: Daemon, args: dict[str, Any]) -> StopReply:  # noqa: ARG001
    """End the hand Dictation and return what was said."""
    dictation_id, text = await daemon.end_dictation()
    return StopReply(dictation_id=dictation_id, text=text)


@operation("text", reply=TextReply)
async def text(daemon: Daemon, args: dict[str, Any]) -> TextReply:  # noqa: ARG001
    """The text of the last Dictation."""
    return TextReply(text=daemon.last_text)


@operation("register", reply=RegisterReply, args=RegisterArgs)
async def register(daemon: Daemon, args: RegisterArgs) -> RegisterReply:
    """Register this agent session and get its agent ID; the same session gets the same ID back."""
    daemon.require_agents_allowed()
    daemon.forget_expired()
    agent, resumed = daemon.agents.register(
        harness=args.harness or "",
        session=args.session,
        folder=args.folder or "",
        tty=args.tty,
        env=args.env,
        lineage=await asyncio.to_thread(daemon.engine.processes.lineage, args.pid)
        if args.pid
        else [],
    )
    adapter = daemon.adapter_for(agent)
    if adapter:
        await asyncio.to_thread(adapter.register, agent)
    return RegisterReply(
        agent_id=agent.id,
        name=agent.name,
        resumed=resumed,
        delivery=Delivery(
            wakes_idle=adapter.wakes_idle,
            mid_turn=adapter.mid_turn,
            wait_only=adapter.wait_only,
        )
        if adapter
        else None,
    )


@operation("rename", reply=RenameReply, args=RenameArgs)
async def rename(daemon: Daemon, args: RenameArgs) -> RenameReply:
    """Rename this agent when the person tells you a name ("call yourself docs"); vox adds a number if another agent has it, and replies with the name it set."""
    daemon.require_agents_allowed()
    agent = daemon.agent_for(args.agent)
    named = daemon.agents.rename(agent.id, args.name.strip() or agent.name)
    daemon.engine.display.notice(f"{agent.name} is now called {named.name}")
    return RenameReply(agent_id=named.id, name=named.name)


@operation("unregister", reply=UnregisterReply, args=UnregisterArgs)
async def unregister(daemon: Daemon, args: UnregisterArgs) -> UnregisterReply:
    """Tell vox this agent session closed; its messages wait until it resumes."""
    daemon.require_agents_allowed()
    agent = daemon.agent_for(args.agent)
    daemon.agents.close_session(agent.id, daemon.engine.clock.now())
    adapter = daemon.adapter_for(agent)
    if adapter:
        await asyncio.to_thread(adapter.unregister, agent)
    return UnregisterReply(agent_id=agent.id)


@operation("inbox", reply=InboxReply, args=InboxArgs)
async def inbox(daemon: Daemon, args: InboxArgs) -> InboxReply:
    """Read the messages spoken to this agent; wait=true holds the call until one arrives or the timeout (default 55 s) passes, returning an empty list, so call again."""
    daemon.require_agents_allowed()
    messages = await daemon.read_inbox(
        args.agent, wait=args.wait, timeout=args.timeout, include_read=args.all
    )
    return InboxReply(messages=messages)


@operation("say", reply=SayReply, args=SayArgs)
async def say(daemon: Daemon, args: SayArgs) -> SayReply:
    """Say a short update aloud, with your name first. Returns an ID at once; nothing is read back. Dropped while the person has muted speech."""
    daemon.require_agents_allowed()
    agent = daemon.agent_for(args.agent)
    speaking = daemon.settings.current.speaking
    utterance_id = uuid4().hex[:8]
    if daemon.mute.muted or not speaking.enabled:
        return SayReply(id=utterance_id, dropped=True)
    text = f"{agent.name} here: {args.text}" if speaking.say_name_first else args.text
    daemon.speaker.enqueue(Utterance(utterance_id, agent.id, text))
    return SayReply(id=utterance_id)


@operation("mute", reply=MuteReply)
async def mute(daemon: Daemon, args: dict[str, Any]) -> MuteReply:  # noqa: ARG001
    """Silence every agent: what plays stops, and updates sent while muted are dropped. Only the person can unmute."""
    daemon.mute.set(muted=True)
    daemon.speaker.clear()
    return MuteReply(muted=True)


@operation("unmute", reply=MuteReply, mcp=False)
async def unmute(daemon: Daemon, args: dict[str, Any]) -> MuteReply:  # noqa: ARG001
    """Let agents speak again; the person's command only, never offered to agents."""
    daemon.mute.set(muted=False)
    return MuteReply(muted=False)


@operation("ask", reply=AskReply, args=AskArgs)
async def ask(daemon: Daemon, args: AskArgs) -> AskReply:
    """Put a Question to the person and keep working; returns its question ID at once. The answer arrives in your Inbox as an `answer` message (or `expired` if you set a timeout)."""
    daemon.require_agents_allowed()
    agent = daemon.agent_for(args.agent)
    timeout = (
        daemon.settings.current.questions.timeout_seconds
        if args.timeout is None
        else args.timeout
    )
    question = daemon.agents.add_question(
        agent.id,
        args.text,
        daemon.engine.clock.now(),
        timeout,
        open_mic=args.open_mic and daemon.settings.current.questions.open_mic,
    )
    daemon.notify_question(question)  # shown even while muted: the agent needs you
    speaking = daemon.settings.current.speaking
    if not daemon.mute.muted and speaking.enabled:
        daemon.speaker.enqueue(
            Utterance(
                uuid4().hex[:8],
                agent.id,
                f"{agent.name} asks: {args.text}",
                kind="question",
                question_id=question.id,
                open_mic=question.open_mic,
            )
        )
    return AskReply(question_id=question.id)


@operation("cancel", reply=CancelReply, args=CancelArgs)
async def cancel(daemon: Daemon, args: CancelArgs) -> CancelReply:
    """Withdraw a Question that no longer matters; `unknown_question` if it is not waiting."""
    daemon.require_agents_allowed()
    await daemon.expire_questions()
    if not daemon.agents.close_question(args.question, "cancelled"):
        raise ProtocolError(ErrorKind.UNKNOWN_QUESTION)
    daemon.show_next_question()
    return CancelReply(question_id=args.question)
