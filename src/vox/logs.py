"""The Daemon's log and crash reports: events and timings, never spoken text.

The log holds events, timings, errors and the settings-change audit. Transcribed or
spoken text goes through `debug_text` only, which the file records at the `debug`
level alone; that level is off by default and says so when it is on. A crash report
holds the exception's type and its frames, never its message, since a message can
carry text. Audio is never written anywhere.
"""

import logging
import os
import sys
import traceback
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

KEEP_DAYS = 7
LOG_NAME = "daemon.log"
CRASH_DIR = "crashes"
DEBUG_WARNING = (
    "Debug logging is on: transcribed and spoken text may be logged. "
    "Turn it off with `vox config set daemon.log_level info`."
)

logger = logging.getLogger("vox")


def log_dir() -> Path:
    """The Daemon's log folder: `$VOX_LOG_HOME`, else the OS log path."""
    configured = os.environ.get("VOX_LOG_HOME")
    if configured:
        return Path(configured)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "vox"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home()) / "vox" / "Logs"
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local" / "state") / "vox"


def debug_text(log: logging.Logger, label: str, text: str) -> None:
    """Log `text` at `debug` only; the one way text may reach the log."""
    log.debug("%s: %r", label, text)


@dataclass
class LogHandle:
    """The Daemon's file handler on the `vox` logger."""

    handlers: list[logging.Handler]
    _previous_level: int

    def set_level(self, level: str) -> None:
        """Switch between `info` and `debug`; `debug` warns that text may be logged."""
        debug = level == "debug"
        for handler in self.handlers:
            handler.setLevel(logging.DEBUG if debug else logging.INFO)
        if debug:
            logger.warning(DEBUG_WARNING)

    def close(self) -> None:
        """Detach and close the handlers."""
        for handler in self.handlers:
            logger.removeHandler(handler)
            handler.close()
        logger.setLevel(self._previous_level)


def attach(directory: Path, level: str) -> LogHandle:
    """Write the `vox` logger to `directory`, rotated daily, kept 7 days."""
    directory.mkdir(parents=True, exist_ok=True)
    handler = TimedRotatingFileHandler(
        directory / LOG_NAME, when="midnight", backupCount=KEEP_DAYS, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    previous = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    handle = LogHandle([handler], previous)
    handle.set_level(level)
    return handle


def write_crash(directory: Path, error: BaseException, now: datetime) -> Path:
    """Write a crash report to `directory/crashes`: type and frames, no message."""
    crashes = directory / CRASH_DIR
    crashes.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%S%f")
    path = crashes / f"crash-{stamp}.txt"
    lines = [f"time: {now.isoformat()}", f"error: {type(error).__qualname__}", ""]
    for frame in traceback.extract_tb(error.__traceback__):
        lines.append(f"{frame.filename}:{frame.lineno} in {frame.name}")
        if frame.line:
            lines.append(f"    {frame.line}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.error("crash %s: %s", path.name, type(error).__qualname__)
    return path
