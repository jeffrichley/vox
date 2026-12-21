"""The Daemon: one per person, runs the Engine and answers Surfaces.

Add an operation with `@operation("name", reply=SomeReply)` on a handler
`async def handler(daemon: Daemon, args: dict[str, Any]) -> SomeReply`; raise
`ProtocolError(kind)` to refuse. The registry also drives schema generation and the
CLI/MCP twins, so a new operation touches nothing in this file's core.
"""

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version
from os import getpid
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from vox.cleanup import WORD_LIST_FILE, read_word_list
from vox.cleanup import clean as clean_text
from vox.connection import AlreadyListeningError, Endpoint
from vox.engine import Engine, MicPermissionError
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

    def __init__(
        self,
        engine: Engine,
        endpoint: Endpoint,
        settings: SettingsStore | None = None,
        poll_seconds: float = 0.5,
    ) -> None:
        """Build a Daemon on `engine`, to listen at `endpoint`.

        `settings` is the live settings other code reads (`daemon.settings.current`)
        and subscribes to; by default the person's file at the OS config path. The
        file is checked for hand edits every `poll_seconds`.
        """
        self.engine = engine
        self.endpoint = endpoint
        self.settings = settings or SettingsStore(default_path())
        self.poll_seconds = poll_seconds
        self.started_at: datetime = engine.clock.now()
        self._stop: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.dictation_id: str | None = None
        """The ID of the hand Dictation running now, if any."""
        self.last_text = ""
        """The text of the last Dictation."""
        self._mic_open = False
        self.settings.subscribe(self._announce_agent_change)

    def _announce_agent_change(self, event: ChangeEvent) -> None:
        """Show the person a setting an agent changed; nothing is spoken."""
        if event.who.startswith(AGENT_PREFIX):
            agent = event.who.removeprefix(AGENT_PREFIX)
            name = event.key.partition(".")[2]
            self.engine.notifier.notify(f"{agent} set {name} → {event.new}")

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
        watcher = asyncio.create_task(self._watch_settings())
        try:
            await asyncio.to_thread(self.engine.voice_detector.prepare)
            await asyncio.to_thread(self.engine.speech_to_text.prepare)
            # A Dictation retries, so granting the permission later works.
            with contextlib.suppress(ProtocolError):
                self.open_mic()
            if on_ready:
                on_ready()
            await self._stop.wait()
        finally:
            watcher.cancel()
            server.close()
            await server.wait_closed()
            self.endpoint.cleanup()
            if self._mic_open:
                self.engine.audio_in.close()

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
            return error.reply().model_dump_json().encode()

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
    return ConfigSetReply(
        key=key,
        value=store.get(key),
        restart_only=restart_only,
        message="takes effect on restart" if restart_only else None,
    )


@operation("start", reply=StartReply)
async def start(daemon: Daemon, args: dict[str, Any]) -> StartReply:  # noqa: ARG001
    """Begin a hand Dictation."""
    if daemon.dictation_id:
        raise ProtocolError(ErrorKind.MIC_BUSY)
    daemon.open_mic()
    daemon.dictation_id = uuid4().hex[:8]
    daemon.engine.audio_in.start()
    return StartReply(dictation_id=daemon.dictation_id)


@operation("stop", reply=StopReply)
async def stop(daemon: Daemon, args: dict[str, Any]) -> StopReply:  # noqa: ARG001
    """End the hand Dictation and return what was said."""
    dictation_id = daemon.dictation_id
    if dictation_id is None:
        raise ProtocolError(ErrorKind.INVALID_REQUEST, "No Dictation is running.")
    engine = daemon.engine
    engine.audio_in.stop()
    daemon.dictation_id = None
    chunks = []
    while chunk := engine.audio_in.read():
        chunks.append(chunk)
    audio = await asyncio.to_thread(engine.voice_detector.speech_only, b"".join(chunks))
    text = (
        await asyncio.to_thread(engine.speech_to_text.transcribe, audio)
        if audio
        else ""
    )
    text = daemon.clean(text)
    daemon.last_text = text
    return StopReply(dictation_id=dictation_id, text=text)


@operation("text", reply=TextReply)
async def text(daemon: Daemon, args: dict[str, Any]) -> TextReply:  # noqa: ARG001
    """The text of the last Dictation."""
    return TextReply(text=daemon.last_text)
