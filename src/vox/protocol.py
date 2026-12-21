"""The public protocol: the envelope, the replies and the errors.

Every reply carries `"protocol": 1`, separate from the package version: additions keep
the number, removals or changes bump it. Preview until vox 1.0. The JSON Schemas in
`schemas/` are generated from the models here (`just schemas`) and checked in CI.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PROTOCOL_VERSION: Literal[1] = 1


class Request(BaseModel):
    """One line from a Surface to the Daemon."""

    model_config = ConfigDict(extra="forbid")

    protocol: Literal[1] = PROTOCOL_VERSION
    op: str
    args: dict[str, Any] = Field(default_factory=dict)


class Reply(BaseModel):
    """The envelope every successful reply shares; an operation's reply extends it."""

    protocol: Literal[1] = PROTOCOL_VERSION
    ok: Literal[True] = True


class ErrorKind(StrEnum):
    """Every error a Surface can see; each has a message that says how to fix it."""

    DAEMON_NOT_RUNNING = "daemon_not_running"
    AGENTS_NOT_ALLOWED = "agents_not_allowed"
    MIC_PERMISSION_NEEDED = "mic_permission_needed"
    ACCESSIBILITY_PERMISSION_NEEDED = "accessibility_permission_needed"
    MIC_BUSY = "mic_busy"
    UNKNOWN_AGENT = "unknown_agent"
    UNKNOWN_QUESTION = "unknown_question"
    INVALID_REQUEST = "invalid_request"
    UNKNOWN_SETTING = "unknown_setting"
    INVALID_SETTING = "invalid_setting"
    SETTINGS_INVALID = "settings_invalid"
    INTERNAL_ERROR = "internal_error"


FIX_IT: dict[ErrorKind, str] = {
    ErrorKind.DAEMON_NOT_RUNNING: (
        "The vox Daemon is not running. Start it with `vox daemon`, "
        "or open the vox app."
    ),
    ErrorKind.AGENTS_NOT_ALLOWED: (
        "Agents may not use vox yet. Allow them once with "
        "`vox config set daemon.agents_allowed true`."
    ),
    ErrorKind.MIC_PERMISSION_NEEDED: (
        "vox has no microphone permission. Grant it in System Settings, "
        "Privacy & Security, Microphone."
    ),
    ErrorKind.ACCESSIBILITY_PERMISSION_NEEDED: (
        "vox cannot watch the keyboard for its hotkeys. Grant Accessibility in "
        "System Settings, Privacy & Security, Accessibility, then restart vox."
    ),
    ErrorKind.MIC_BUSY: (
        "The microphone is in use by another Dictation. Stop it with `vox stop`."
    ),
    ErrorKind.UNKNOWN_AGENT: (
        "No agent has that ID. Register with `vox agent register`; "
        "a session closed for over a week is forgotten."
    ),
    ErrorKind.UNKNOWN_QUESTION: (
        "No pending Question has that ID. It may have been answered or withdrawn."
    ),
    ErrorKind.INVALID_REQUEST: (
        "The request is malformed. Check the arguments against docs/protocol.md."
    ),
    ErrorKind.UNKNOWN_SETTING: (
        "No setting has that name. List them with `vox config list`."
    ),
    ErrorKind.INVALID_SETTING: "That value does not fit the setting.",
    ErrorKind.SETTINGS_INVALID: (
        "Fix it with `vox config edit`; the last good settings keep running."
    ),
    ErrorKind.INTERNAL_ERROR: (
        "vox hit an unexpected error and wrote a crash report. "
        "Run `vox report` to bundle it for a GitHub issue."
    ),
}


class ErrorBody(BaseModel):
    """What went wrong and how to fix it."""

    kind: ErrorKind
    message: str


class ErrorReply(BaseModel):
    """The reply to a request that failed."""

    protocol: Literal[1] = PROTOCOL_VERSION
    ok: Literal[False] = False
    error: ErrorBody


class ProtocolError(Exception):
    """Raised by an operation, or the client, to answer with an error reply."""

    def __init__(self, kind: ErrorKind, detail: str | None = None) -> None:
        """Build an error of `kind`; `detail` is appended to the fix-it message."""
        message = FIX_IT[kind]
        if detail:
            message = f"{detail} {message}"
        super().__init__(message)
        self.kind = kind
        self.message = message

    def reply(self) -> ErrorReply:
        """The wire form of this error."""
        return ErrorReply(error=ErrorBody(kind=self.kind, message=self.message))


def missing_argument(name: str) -> ProtocolError:
    """The refusal for a request that leaves out `name`."""
    return ProtocolError(ErrorKind.INVALID_REQUEST, f"`{name}` is required.")


def no_dictation_running() -> ProtocolError:
    """The refusal for ending a Dictation when none runs."""
    return ProtocolError(ErrorKind.INVALID_REQUEST, "No Dictation is running.")


def no_such_operation(name: str) -> ProtocolError:
    """The refusal for a request naming an operation (or MCP tool) there is not."""
    return ProtocolError(ErrorKind.INVALID_REQUEST, f"No operation named `{name}`.")


class DaemonInfo(BaseModel):
    """Which Daemon answered."""

    version: str
    pid: int


class PendingQuestion(BaseModel):
    """A Question waiting for its answer."""

    id: str
    agent_id: str
    agent: str
    text: str
    time: datetime
    expires_at: datetime | None = None


class StatusReply(Reply):
    """The Daemon's state: Daemon, mic, mute and pending Questions."""

    daemon: DaemonInfo
    uptime_seconds: int
    mic: Literal["idle", "recording"]
    muted: bool
    pending_questions: int
    questions: list[PendingQuestion] = Field(default_factory=list)
    settings_error: str | None = None
    settings_warnings: list[str] = Field(default_factory=list)
    update_available: str | None = None


class StartReply(Reply):
    """A hand Dictation began."""

    dictation_id: str


class StopReply(Reply):
    """A hand Dictation ended with this text."""

    dictation_id: str
    text: str


class TextReply(Reply):
    """The text of the last Dictation; empty if there has been none."""

    text: str


SettingValue = bool | int | float | str | list[str]


class ConfigListReply(Reply):
    """Every setting, by dotted key."""

    path: str
    settings: dict[str, SettingValue]
    restart_only: list[str]
    pending_restart: list[str]
    warnings: list[str]
    error: str | None = None


class ConfigGetReply(Reply):
    """One setting."""

    key: str
    value: SettingValue
    restart_only: bool
    pending_restart: bool


class ConfigSetReply(Reply):
    """A setting was changed; restart-only ones say when they take effect."""

    key: str
    value: SettingValue
    restart_only: bool
    message: str | None = None


MAX_SAY_CHARACTERS = 500


class _Args(BaseModel):
    """What an operation's arguments extend: strict, and no unknown names."""

    model_config = ConfigDict(extra="forbid", strict=True)


class RegisterArgs(_Args):
    """A session announcing itself; a Harness adapter's hook fills in what it knows."""

    session: str | None = Field(
        default=None, description="The harness's session ID; the same one resumes."
    )
    harness: str | None = Field(
        default=None, description="The harness's name, if vox has an adapter for it."
    )
    folder: str | None = Field(
        default=None, description="The session's folder; the agent is named after it."
    )
    tty: str | None = Field(default=None, description="The tty of the agent's process.")
    env: dict[str, str] = Field(
        default_factory=dict, description="The terminal's environment variables."
    )
    pid: int | None = Field(
        default=None,
        description="A process of the agent or under it; vox finds the app it runs in.",
    )


class RenameArgs(_Args):
    """What to call an agent."""

    agent: str = Field(description="The agent ID from `register`.")
    name: str = Field(
        min_length=1,
        max_length=40,
        description="The name the person can say; vox adds a number if it is taken.",
    )


class RenameReply(Reply):
    """The agent's name now."""

    agent_id: str
    name: str


class UnregisterArgs(_Args):
    """The session that closed."""

    agent: str = Field(description="The agent ID.")


class InboxArgs(_Args):
    """Which messages to read, and whether to wait for one."""

    agent: str = Field(description="The agent ID from `register`.")
    wait: bool = Field(default=False, description="Wait for a message to arrive.")
    timeout: float | None = Field(
        default=None,
        ge=0,
        description="Seconds to wait; default is the `[inbox]` setting (55).",
    )
    all: bool = Field(default=False, description="Also re-read delivered messages.")


class Delivery(BaseModel):
    """How a Harness adapter reaches its sessions (its capability flags)."""

    wakes_idle: bool
    mid_turn: bool
    wait_only: bool


class RegisterReply(Reply):
    """The agent's ID and name; `delivery` is null when no adapter serves it."""

    agent_id: str
    name: str
    resumed: bool
    delivery: Delivery | None = None


class SayArgs(_Args):
    """A short update for the person to hear."""

    agent: str = Field(description="The agent ID from `register`.")
    text: str = Field(
        min_length=1,
        max_length=MAX_SAY_CHARACTERS,
        description="The update, a sentence or two; vox says the agent's name first.",
    )


class SayReply(Reply):
    """The update was taken; `dropped` is true if it will not be heard (muted or off)."""

    id: str
    dropped: bool = False


class MuteReply(Reply):
    """Whether every agent is muted now."""

    muted: bool


class UnregisterReply(Reply):
    """The session is closed; its messages wait for it to resume."""

    agent_id: str


MessageKind = Literal["answer", "message", "expired"]

ANSWER_ALOUD = (
    "(The person is not looking at this session: answer with `vox say`, short and"
    " spoken, as well as in text.)"
)


class InboxMessage(BaseModel):
    """One message in an agent's Inbox."""

    id: str
    kind: MessageKind
    question_id: str | None = None
    text: str
    time: datetime
    reply_aloud: bool = False
    """The person is not looking at this agent: answer with `vox say`, not only in text."""

    @property
    def heard(self) -> str:
        """The text with the instruction to answer aloud, when there is one."""
        return f"{self.text} {ANSWER_ALOUD}" if self.reply_aloud else self.text


class InboxReply(Reply):
    """The messages read, oldest first; empty when a wait timed out."""

    messages: list[InboxMessage]


class AskArgs(_Args):
    """A Question to put to the person."""

    agent: str = Field(description="The agent ID from `register`.")
    text: str = Field(min_length=1, description="The Question, one or two sentences.")
    timeout: float | None = Field(
        default=None,
        ge=0,
        description="Seconds until an unanswered Question expires; 0 never; "
        "default is the `[questions]` setting (off).",
    )
    open_mic: bool = Field(
        default=False,
        description="Open the mic by itself after the Question is spoken, so the "
        "person answers aloud; it goes to you. Needs `[questions] open_mic` on.",
    )


class AskReply(Reply):
    """The Question is queued; its answer arrives in the agent's Inbox."""

    question_id: str


class CancelArgs(_Args):
    """The Question to withdraw."""

    question: str = Field(description="The question ID from `ask`.")


class CancelReply(Reply):
    """The Question was withdrawn."""

    question_id: str
