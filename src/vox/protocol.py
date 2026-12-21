"""The public protocol: the envelope, the replies and the errors.

Every reply carries `"protocol": 1`, separate from the package version: additions keep
the number, removals or changes bump it. Preview until vox 1.0. The JSON Schemas in
`schemas/` are generated from the models here (`just schemas`) and checked in CI.
"""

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
        "Agents are not allowed to do this. Change it in the vox settings."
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
    ErrorKind.UNKNOWN_AGENT: ("No agent has that name. List agents with `vox status`."),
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


class DaemonInfo(BaseModel):
    """Which Daemon answered."""

    version: str
    pid: int


class StatusReply(Reply):
    """The Daemon's state: Daemon, mic, mute and pending Questions."""

    daemon: DaemonInfo
    uptime_seconds: int
    mic: Literal["idle", "recording"]
    muted: bool
    pending_questions: int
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
