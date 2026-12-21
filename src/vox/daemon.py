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
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from vox.connection import AlreadyListeningError, Endpoint
from vox.engine import Engine, MicPermissionError
from vox.protocol import (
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

    def __init__(self, engine: Engine, endpoint: Endpoint) -> None:
        """Build a Daemon on `engine`, to listen at `endpoint`."""
        self.engine = engine
        self.endpoint = endpoint
        self.started_at: datetime = engine.clock.now()
        self._stop: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.dictation_id: str | None = None
        """The ID of the hand Dictation running now, if any."""
        self.last_text = ""
        """The text of the last Dictation."""
        self._mic_open = False

    def open_mic(self) -> None:
        """Open the mic if it is not open; raises ProtocolError without permission."""
        if self._mic_open:
            return
        try:
            self.engine.audio_in.open()
        except MicPermissionError as error:
            raise ProtocolError(ErrorKind.MIC_PERMISSION_NEEDED) from error
        self._mic_open = True

    async def serve(self, on_ready: Callable[[], None] | None = None) -> None:
        """Listen until `stop()`; raises DaemonAlreadyRunningError if one is up."""
        try:
            server = await self.endpoint.listen(self._handle)
        except AlreadyListeningError as error:
            raise DaemonAlreadyRunningError from error
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        self.started_at = self.engine.clock.now()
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
            server.close()
            await server.wait_closed()
            self.endpoint.cleanup()
            if self._mic_open:
                self.engine.audio_in.close()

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
    uptime = daemon.engine.clock.now() - daemon.started_at
    return StatusReply(
        daemon=DaemonInfo(version=version("vox-core"), pid=getpid()),
        uptime_seconds=int(uptime.total_seconds()),
        mic="recording" if daemon.dictation_id else "idle",
        muted=False,
        pending_questions=0,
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
    daemon.last_text = text
    return StopReply(dictation_id=dictation_id, text=text)


@operation("text", reply=TextReply)
async def text(daemon: Daemon, args: dict[str, Any]) -> TextReply:  # noqa: ARG001
    """The text of the last Dictation."""
    return TextReply(text=daemon.last_text)
