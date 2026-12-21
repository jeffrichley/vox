"""The Daemon: one per person, runs the Engine and answers Surfaces.

Add an operation with `@operation("name", reply=SomeReply)` on a handler
`async def handler(daemon: Daemon, args: dict[str, Any]) -> SomeReply`; raise
`ProtocolError(kind)` to refuse. The registry also drives schema generation and the
CLI/MCP twins, so a new operation touches nothing in this file's core.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version
from os import getpid
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from vox import logs, updates
from vox.cleanup import WORD_LIST_FILE, read_word_list
from vox.cleanup import clean as clean_text
from vox.connection import AlreadyListeningError, Endpoint
from vox.engine import (
    SAMPLE_RATE,
    AccessibilityPermissionError,
    Cue,
    Engine,
    MicLostError,
    MicPermissionError,
)
from vox.hotkeys import (
    Action,
    Begin,
    Cancel,
    Finish,
    HotkeyMachine,
    Mode,
    parse_chord,
)
from vox.protocol import (
    ConfigGetReply,
    ConfigListReply,
    ConfigSetReply,
    DaemonInfo,
    ErrorKind,
    ProtocolError,
    Reply,
    Request,
    StartReply,
    StatusReply,
    StopReply,
    TextReply,
)
from vox.settings import (
    AGENT_PREFIX,
    ChangeEvent,
    SettingsError,
    SettingsStore,
    default_path,
)

logger = logging.getLogger("vox.daemon")

HEARING_POLL_SECONDS = 0.01
DELIVERY_GRACE_SECONDS = 10.0
"""How long shutdown waits for a Dictation being delivered before closing the mic."""


class DaemonAlreadyRunningError(Exception):
    """A Daemon is already running for this person."""


Handler = Callable[["Daemon", dict[str, Any]], Awaitable[Reply]]


@dataclass(frozen=True)
class Operation:
    """One registered operation: its name, handler and reply model."""

    name: str
    handler: Handler
    reply: type[Reply]


OPERATIONS: dict[str, Operation] = {}


def operation(name: str, reply: type[Reply]) -> Callable[[Handler], Handler]:
    """Register `handler` as the operation `name`, replying with `reply`."""

    def register(handler: Handler) -> Handler:
        OPERATIONS[name] = Operation(name=name, handler=handler, reply=reply)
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
        *,
        fetch_latest: updates.Fetch | None = None,
        log_directory: Path | None = None,
    ) -> None:
        """Build a Daemon on `engine`, to listen at `endpoint`.

        `settings` is the live settings other code reads (`daemon.settings.current`)
        and subscribes to; by default the person's file at the OS config path. The
        file is checked for hand edits every `poll_seconds`.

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
        self._listening = False
        """Whether the on-screen "listening" is up (real audio has arrived)."""
        self._watching: asyncio.Task[None] | None = None
        self._deliveries = 0
        """Dictations being delivered now: the mic closes only after they finish."""
        self.settings.subscribe(self._announce_agent_change)
        self._keys = self._key_machine()
        self._key_queue: asyncio.Queue[tuple[str, bool]] | None = None

    def _key_machine(self) -> HotkeyMachine:
        keys = self.settings.current.keys
        return HotkeyMachine(
            paste=parse_chord(keys.paste),
            paste_and_enter=parse_chord(keys.paste_and_enter),
            agent=parse_chord(keys.agent),
            toggle=parse_chord(keys.toggle),
        )

    def begin_dictation(self) -> str:
        """Start a Dictation: mic kept, indicator shown, start sound played."""
        if self.dictation_id:
            raise ProtocolError(ErrorKind.MIC_BUSY)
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
        if self._listening:
            self._listening = False
            self.engine.display.indicator(False)

    def _show_listening(self) -> None:
        self._listening = True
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
            return await self._deliver(dictation_id, began)
        finally:
            self._deliveries -= 1

    async def _deliver(self, dictation_id: str, began: datetime) -> tuple[str, str]:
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
            case Finish(mode=Mode.AGENT):
                self.cancel_dictation()  # agent Dictations arrive with the Inbox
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

    def _announce_agent_change(self, event: ChangeEvent) -> None:
        """Show the person a setting an agent changed; nothing is spoken."""
        if event.who.startswith(AGENT_PREFIX):
            agent = event.who.removeprefix(AGENT_PREFIX)
            name = event.key.partition(".")[2]
            self.engine.display.notice(f"{agent} set {name} → {event.new}")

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
            self.engine.hotkeys.stop()
            await self._finish_deliveries()
            watcher.cancel()
            keys_task.cancel()
            self.engine.display.close()
            updater.cancel()
            server.close()
            await server.wait_closed()
            self.endpoint.cleanup()
            if self._mic_open:
                self.engine.audio_in.close()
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
            self._loop.call_soon_threadsafe(self._stop.set)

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
        return await spec.handler(self, request.args)


@operation("status", reply=StatusReply)
async def status(daemon: Daemon, args: dict[str, Any]) -> StatusReply:  # noqa: ARG001
    """The Daemon's state."""
    daemon.settings.reload_if_changed()
    uptime = daemon.engine.clock.now() - daemon.started_at
    return StatusReply(
        daemon=DaemonInfo(version=version("vox-core"), pid=getpid()),
        uptime_seconds=int(uptime.total_seconds()),
        mic="recording" if daemon.dictation_id else "idle",
        muted=False,
        pending_questions=0,
        settings_error=daemon.settings.error,
        settings_warnings=daemon.settings.warnings,
        update_available=daemon.update_available,
    )


def _refuse(error: SettingsError) -> ProtocolError:
    return ProtocolError(ErrorKind(error.kind), error.message)


def _key(args: dict[str, Any]) -> str:
    key = args.get("key")
    if not isinstance(key, str):
        raise ProtocolError(ErrorKind.INVALID_REQUEST, "`key` is required.")
    return key


@operation("config_list", reply=ConfigListReply)
async def config_list(daemon: Daemon, args: dict[str, Any]) -> ConfigListReply:  # noqa: ARG001
    """Every setting."""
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
