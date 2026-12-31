"""Settings: one TOML file per person per machine, owned by the Daemon.

Every behaviour is a setting with a default, so vox runs on an empty file. The
Daemon reads the file, notices hand edits, and writes it back with `tomlkit` so the
person's comments survive. Other Daemon code reads `store.current` (a frozen
`Settings`) and `store.subscribe`s to be told what changed. Mute is state and the word
list is data; neither lives here.

Add a setting by adding a field to its section model with a default; mark it
restart-only with `restart_only=True` in `setting()`.
"""

import contextlib
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import tomlkit
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from tomlkit.exceptions import TOMLKitError

from vox.hotkeys import ChordError, parse_chord

logger = logging.getLogger("vox.settings")

CURRENT_VERSION = 1
HAND_EDIT = "hand edit"
AGENT_PREFIX = "agent "
HEADER = "# vox settings. Edit by hand or with `vox config`; comments are kept.\n"


Value = bool | int | float | str | list[str]


def setting(default: Value, *, restart_only: bool = False) -> Any:  # noqa: ANN401  # typed as the field it fills, which pydantic reads as Any
    """A settings field with its default, optionally taking effect only on restart."""
    return Field(default=default, json_schema_extra={"restart_only": restart_only})


class _Section(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="ignore")


class Keys(_Section):
    """Hotkeys."""

    paste: str = setting("right_command")
    paste_and_enter: str = setting("right_option")
    agent: str = setting("right_command+right_option")
    toggle: str = setting("right_control")
    number_keys: bool = setting(True)

    @field_validator("paste", "paste_and_enter", "agent", "toggle")
    @classmethod
    def _is_a_chord(cls, value: str) -> str:
        try:
            parse_chord(value)
        except ChordError as error:
            raise ValueError(str(error)) from error
        return value


class Routing(_Section):
    """Which agent hears what."""

    spoken_names: bool = setting(True)  # a name said first picks the agent
    spoken_name_beats_focus: bool = setting(True)
    name_matching: Literal["strict", "loose"] = setting("strict")
    use_focus: bool = setting(True)  # the agent in focus gets the words
    use_just_spoke: bool = setting(True)  # else the agent that just spoke
    question_target_seconds: int = setting(30)  # how long after a Question
    update_target_seconds: int = setting(8)  # how long after an update
    use_only_asking: bool = setting(True)  # else the only agent with a Question
    use_only_running: bool = setting(True)  # else the only agent running
    unsure: Literal["ask", "last"] = setting("ask")  # else ask for a number, or last
    unsent_seconds: int = setting(10)  # how long vox keeps words while it asks
    answer_goes_to_asker: bool = setting(True)


class Speaking(_Section):
    """How vox speaks."""

    enabled: bool = setting(True)
    voice: str = setting("anna")
    voice_file: str = setting("")  # empty: none
    say_name_first: bool = setting(True)
    unfocused_answer_aloud: bool = setting(True)
    order: list[Literal["questions", "focused", "oldest"]] = setting(
        ["questions", "focused", "oldest"]
    )


class Questions(_Section):
    """Questions agents ask."""

    open_mic: bool = setting(True)
    open_mic_silence_seconds: float = setting(10.0)  # nobody speaks: close; 0: off
    answer_silence_seconds: float = setting(1.5)  # silence that ends an answer
    timeout_seconds: float = setting(0.0)  # 0: off


class Inbox(_Section):
    """The agents' inbox."""

    message_lifetime_days: int = setting(7)
    waiting_call_seconds: int = setting(55)


class Adapters(_Section):
    """Each Harness adapter and Terminal adapter, on or off; absent means on."""

    model_config = ConfigDict(frozen=True, strict=True, extra="allow")

    @model_validator(mode="after")
    def _only_booleans(self) -> "Adapters":
        for name, value in (self.model_extra or {}).items():
            if not isinstance(value, bool):
                raise ValueError(f"{name}: Input should be a valid boolean")
        return self

    def is_enabled(self, name: str) -> bool:
        """Whether the adapter `name` is on."""
        return bool((self.model_extra or {}).get(name, True))


class Engine(_Section):
    """The speech engine."""

    speech_model: str = setting("parakeet-v3-int8", restart_only=True)
    word_list: bool = setting(True)
    word_list_path: str = setting("")  # empty: beside the settings file
    filler_cleanup: bool = setting(True)


class DaemonSettings(_Section):
    """The Daemon itself."""

    socket: str = setting("", restart_only=True)  # empty: in the vox home
    agents_allowed: bool = setting(False)  # agent access is off until allowed once
    check_for_updates: bool = setting(True)  # daily, sends only version and OS
    log_level: Literal["info", "debug"] = setting("info")  # debug may log text


class Settings(_Section):
    """Every setting, by section."""

    version: int = CURRENT_VERSION
    keys: Keys = Keys()
    routing: Routing = Routing()
    speaking: Speaking = Speaking()
    questions: Questions = Questions()
    inbox: Inbox = Inbox()
    adapters: Adapters = Adapters()
    engine: Engine = Engine()
    daemon: DaemonSettings = DaemonSettings()


SECTIONS: dict[str, type[BaseModel]] = {
    name: field.annotation  # type: ignore[misc]  # sections are models by construction
    for name, field in Settings.model_fields.items()
    if name != "version"
}


class SettingsError(Exception):
    """A settings request vox refuses; `kind` is its identity."""

    def __init__(
        self,
        kind: Literal["unknown_setting", "invalid_setting", "settings_invalid"],
        message: str,
    ) -> None:
        """Build a refusal of `kind` saying `message`."""
        super().__init__(message)
        self.kind = kind
        self.message = message


def agent_who(name: str) -> str:
    """The `who` of a change an agent called `name` made."""
    return f"{AGENT_PREFIX}{name}"


@dataclass(frozen=True)
class ChangeEvent:
    """One setting that changed, and who changed it."""

    key: str
    old: Any
    new: Any
    who: str


def config_dir() -> Path:
    """The person's config folder: `$VOX_CONFIG_HOME`, else the OS config path."""
    configured = os.environ.get("VOX_CONFIG_HOME")
    if configured:
        return Path(configured)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "vox"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        return (Path(appdata) if appdata else Path.home()) / "vox"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "vox"


def default_path() -> Path:
    """The settings file's default path."""
    return config_dir() / "config.toml"


def _flatten(values: dict[str, Any]) -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for section, body in values.items():
        if section == "version":
            continue
        for key, value in body.items():
            flat[f"{section}.{key}"] = value
    return flat


def _unknown(data: dict[str, Any]) -> list[str]:
    """Keys in `data` this vox does not know."""
    found: list[str] = []
    for name, value in data.items():
        if name == "version":
            continue
        model = SECTIONS.get(name)
        if model is None:
            found.append(name)
        elif isinstance(value, dict) and name != "adapters":
            found.extend(f"{name}.{k}" for k in value if k not in model.model_fields)
    return found


def _migrate(data: dict[str, Any], version: int) -> dict[str, Any]:
    """Bring an old file's data up to CURRENT_VERSION (v0: no version key)."""
    return {**data, "version": CURRENT_VERSION} if version < CURRENT_VERSION else data


def _describe(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    return f"{where}: {first['msg']}"


class SettingsStore:
    """The live settings: the file, the last good value, errors and subscribers."""

    def __init__(self, path: Path) -> None:
        """Load `path` (creating it with `version = 1` if absent)."""
        self.path = path
        self.current = Settings()
        self.error: str | None = None
        self.warnings: list[str] = []
        self._listeners: list[Callable[[ChangeEvent], None]] = []
        self._stamp: tuple[int, int] | None = None
        if not path.exists():
            with contextlib.suppress(OSError):
                self._write_text(HEADER + f"version = {CURRENT_VERSION}\n")
        self._load(who=HAND_EDIT, notify=False)
        self._started = _restart_values(self.current)

    # --- reading -------------------------------------------------------------

    def get(self, key: str) -> Value:
        """The value of `key` ("section.name")."""
        flat = self.flat()
        if key not in flat:
            raise SettingsError("unknown_setting", f"No setting named `{key}`.")
        value: Value = flat[key]
        return value

    def flat(self) -> dict[str, Any]:
        """Every setting as dotted key to value."""
        return _flatten(self.current.model_dump(exclude={"version"}))

    def restart_only(self, key: str) -> bool:
        """Whether `key` takes effect only on restart."""
        return _is_restart_only(key)

    def restart_only_keys(self) -> list[str]:
        """Every restart-only key."""
        return [key for key in self.flat() if self.restart_only(key)]

    def pending_restart(self) -> list[str]:
        """Restart-only keys changed since the Daemon started."""
        now = _restart_values(self.current)
        return [key for key, value in now.items() if value != self._started[key]]

    def subscribe(self, listener: Callable[[ChangeEvent], None]) -> Callable[[], None]:
        """Call `listener` with each ChangeEvent; returns the way to stop."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    # --- changing ------------------------------------------------------------

    def set(self, key: str, value: Value, *, who: str) -> None:
        """Set `key` to `value` in the file and live; `who` is logged."""
        if self.error is not None:
            raise SettingsError(
                "settings_invalid",
                f"The settings file is invalid ({self.error}); fix it first.",
            )
        section, _, name = key.partition(".")
        model = SECTIONS.get(section)
        if model is None or not name:
            raise SettingsError("unknown_setting", f"No setting named `{key}`.")
        if name not in model.model_fields and section != "adapters":
            raise SettingsError("unknown_setting", f"No setting named `{key}`.")
        data = self.current.model_dump()
        data[section][name] = value
        try:
            new = Settings.model_validate(data)
        except ValidationError as error:
            raise SettingsError("invalid_setting", _describe(error)) from error
        doc = tomlkit.parse(self.path.read_text())
        if section not in doc:
            doc[section] = tomlkit.table()
        doc[section][name] = value
        doc["version"] = CURRENT_VERSION
        self._write_text(tomlkit.dumps(doc))
        self._apply(new, who)

    # --- the file ------------------------------------------------------------

    def reload_if_changed(self) -> bool:
        """Re-read the file if it changed on disk; True if it did."""
        if self._stat() == self._stamp:
            return False
        self._load(who=HAND_EDIT, notify=True)
        return True

    def _stat(self) -> tuple[int, int] | None:
        try:
            info = self.path.stat()
        except OSError:
            return None
        return (info.st_mtime_ns, info.st_size)

    def _write_text(self, text: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(text)
        temp.replace(self.path)
        self._stamp = self._stat()

    def _load(self, *, who: str, notify: bool) -> None:
        self._stamp = self._stat()
        try:
            text = self.path.read_text()
        except FileNotFoundError:
            self.error, self.warnings = None, []
            return
        except OSError as error:
            self.error = f"{self.path.name}: {error.strerror or error}"
            return
        try:
            data: dict[str, Any] = tomlkit.parse(text).unwrap()
        except TOMLKitError as error:
            self.error = f"{self.path.name}: {error}"
            return
        version = data.get("version", 0)
        if not isinstance(version, int) or isinstance(version, bool):
            self.error = f"{self.path.name}: version: Input should be an integer"
            return
        warnings = [f"Unknown setting `{key}` ignored." for key in _unknown(data)]
        if version > CURRENT_VERSION:
            warnings.insert(
                0,
                f"File is version {version}, newer than this vox ({CURRENT_VERSION}).",
            )
        migrated = _migrate(data, version)
        try:
            new = Settings.model_validate(migrated)
        except ValidationError as error:
            self.error = f"{self.path.name}: {_describe(error)}"
            return
        self.error, self.warnings = None, warnings
        # Only at start: a file read while the Daemon runs may be half saved, and writing
        # it back would throw away the rest of the person's edit (#153).
        if migrated is not data and not notify:
            doc = tomlkit.parse(text)
            doc["version"] = CURRENT_VERSION
            with contextlib.suppress(OSError):
                self._write_text(tomlkit.dumps(doc))
        self._apply(new, who, notify=notify)

    def _apply(self, new: Settings, who: str, *, notify: bool = True) -> None:
        old = self.flat()
        self.current = new
        for key, value in self.flat().items():
            before = old.get(key)
            if before != value:
                logger.info("setting %s: %r -> %r (by %s)", key, before, value, who)
                if notify:
                    for listener in list(self._listeners):
                        listener(ChangeEvent(key=key, old=before, new=value, who=who))


def _is_restart_only(key: str) -> bool:
    section, _, name = key.partition(".")
    model = SECTIONS.get(section)
    field = model.model_fields.get(name) if model else None
    extra = field.json_schema_extra if field else None
    return isinstance(extra, dict) and bool(extra.get("restart_only"))


def _restart_values(settings: Settings) -> dict[str, Any]:
    flat = _flatten(settings.model_dump(exclude={"version"}))
    return {key: value for key, value in flat.items() if _is_restart_only(key)}
