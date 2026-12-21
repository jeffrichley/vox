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

from vox.agents import Agent, AgentStore
from vox.connection import AlreadyListeningError, Endpoint
from vox.engine import Engine, HarnessAdapter, MicPermissionError
from vox.protocol import (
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
    ProtocolError,
    RegisterArgs,
    RegisterReply,
    Reply,
    Request,
    StartReply,
    StatusReply,
    StopReply,
    TextReply,
    UnregisterArgs,
    UnregisterReply,
)
from vox.settings import SettingsError, SettingsStore, default_path


class DaemonAlreadyRunningError(Exception):
    """A Daemon is already running for this person."""


logger = logging.getLogger("vox.daemon")

T = TypeVar("T")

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


OPERATIONS: dict[str, Operation] = {}


def operation(
    name: str, reply: type[Reply], args: type[BaseModel] | None = None
) -> Callable[[Handler], Handler]:
    """Register `handler` as the operation `name`, replying with `reply`.

    With `args`, the request's arguments are validated against that model and the
    handler gets the instance; without it the handler gets the raw dict.
    """

    def register(handler: Handler) -> Handler:
        OPERATIONS[name] = Operation(name=name, handler=handler, reply=reply, args=args)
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
        home: Path | None = None,
    ) -> None:
        """Build a Daemon on `engine`, to listen at `endpoint`.

        `settings` is the live settings other code reads (`daemon.settings.current`)
        and subscribes to; by default the person's file at the OS config path. The
        file is checked for hand edits every `poll_seconds`. Agents and their Inboxes
        are kept in `home` (default: the folder holding the endpoint).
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
        self.agents = AgentStore((home or endpoint.path.parent) / "agents.sqlite3")
        """Registered agents and their Inboxes."""
        self._waiters: dict[str, set[asyncio.Event]] = {}
        self._closing = False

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
    ) -> InboxMessage:
        """Put a message in an agent's Inbox and push it if its harness takes pushes.

        A pull-style adapter (`wait_only`) is never pushed to: the session reads the
        message with the waiting call. A push the harness refuses leaves the message
        there too.
        """
        agent = self.agent_for(agent_id)
        now = self.engine.clock.now()
        message = self.agents.add_message(agent_id, kind, text, question_id, now)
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
            self.agents.close()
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
            self.agents.close()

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
    daemon.last_text = text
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
