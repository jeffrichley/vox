"""`vox report`: a bundle a person attaches to a GitHub issue themselves.

It holds the version and OS, the settings, the Daemon logs and the crash reports,
and never transcribed or spoken text: `debug` log lines (the only lines that may hold
text) are left out, crash reports hold no exception messages, and the home folder's
path is hidden. Nothing is sent anywhere.
"""

import json
import platform
import sys
import tomllib
import zipfile
from datetime import datetime
from importlib.metadata import version
from pathlib import Path, PurePath

from pydantic import ValidationError

from vox.logs import CRASH_DIR
from vox.settings import SECTIONS, Settings


def _hide_home(text: str, home: PurePath) -> str:
    """Hide `home`, as written raw and as JSON writes it (Windows doubles each backslash)."""
    if not str(home):
        return text
    escaped = json.dumps(str(home))[1:-1]
    return text.replace(str(home), "~").replace(escaped, "~")


def _without_debug(text: str) -> str:
    return "".join(
        line for line in text.splitlines(keepends=True) if " DEBUG " not in line
    )


def _known_settings(settings_path: Path) -> dict[str, object]:
    """The settings file's known keys and values, nothing else from the file."""
    try:
        data = tomllib.loads(settings_path.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    known: dict[str, object] = {}
    for section, model in SECTIONS.items():
        body = data.get(section)
        if isinstance(body, dict):
            known[section] = {k: v for k, v in body.items() if k in model.model_fields}
    try:  # the settings in effect: the file's values over the defaults
        return Settings.model_validate(known).model_dump(exclude={"version"})
    except ValidationError:
        return known


def build_bundle(
    output: Path,
    *,
    log_directory: Path,
    settings_path: Path,
    home: Path,
    now: datetime,
) -> Path:
    """Write the zip `output` and return it."""
    info = "\n".join(
        [
            f"vox {version('vox-core')}",
            f"os {platform.system()} {platform.release()}",
            f"python {sys.version.split()[0]}",
            f"built {now.isoformat()}",
            "",
        ]
    )
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("info.txt", info)
        settings = json.dumps(_known_settings(settings_path), indent=2)
        bundle.writestr("settings.json", _hide_home(settings, home))
        for log in sorted(log_directory.glob("daemon.log*")):
            text = _without_debug(log.read_text(encoding="utf-8", errors="replace"))
            bundle.writestr(f"logs/{log.name}", _hide_home(text, home))
        for crash in sorted((log_directory / CRASH_DIR).glob("crash-*.txt")):
            text = crash.read_text(encoding="utf-8", errors="replace")
            bundle.writestr(f"crashes/{crash.name}", _hide_home(text, home))
    return output
