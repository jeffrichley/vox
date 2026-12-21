"""The daily update check: the one thing besides the model download that goes online.

It sends the vox version and the OS in the `User-Agent` of one GET to PyPI's public
JSON for `vox-core`, and nothing else. `daemon.check_for_updates` turns it off.
"""

import json
import platform
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

URL = "https://pypi.org/pypi/vox-core/json"
INTERVAL = timedelta(days=1)
STATE_FILE = "update-check.json"

Fetch = Callable[[str, str], str | None]
"""`fetch(version, os_name)` is the newest released version, or None if unknown."""


def os_name() -> str:
    """The OS vox runs on, like `Darwin 25.6.0`."""
    return f"{platform.system()} {platform.release()}"


def pypi_latest(version: str, os: str) -> str | None:
    """Ask PyPI for the newest vox-core, saying only our version and OS."""
    request = urllib.request.Request(  # fixed https URL
        URL, headers={"User-Agent": f"vox/{version} ({os})"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        latest = json.load(response)["info"]["version"]
    return latest if isinstance(latest, str) else None


def newer(latest: str, current: str) -> bool:
    """Whether `latest` is a later release than `current` (dotted numbers)."""

    def parts(v: str) -> tuple[int, ...]:
        numbers = []
        for piece in v.split("."):
            digits = "".join(c for c in piece if c.isdigit())
            numbers.append(int(digits) if digits else 0)
        return tuple(numbers)

    return parts(latest) > parts(current)


class UpdateState:
    """When the last check ran and what it found, kept in the vox home."""

    def __init__(self, home: Path) -> None:
        """Keep the state in `home`."""
        self.path = home / STATE_FILE

    def load(self) -> tuple[datetime | None, str | None]:
        """The time of the last check and the latest version it found."""
        try:
            data = json.loads(self.path.read_text())
            return datetime.fromisoformat(data["checked"]), data.get("latest")
        except (OSError, ValueError, KeyError):
            return None, None

    def save(self, checked: datetime, latest: str | None) -> None:
        """Record a check."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"checked": checked.isoformat(), "latest": latest})
        )
