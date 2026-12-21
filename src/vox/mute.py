"""Mute: state, not a setting.

It lives in its own file so it survives a restart and never appears in the settings
file, where an agent's `config set` could reach it.
"""

from pathlib import Path

MUTE_FILE = "muted"


class MuteState:
    """Whether every agent is silenced; a marker file in the vox home."""

    def __init__(self, home: Path) -> None:
        """Keep the mute in `home`."""
        self._path = home / MUTE_FILE

    @property
    def muted(self) -> bool:
        """Whether speech is muted."""
        return self._path.exists()

    def set(self, *, muted: bool) -> None:
        """Mute or unmute."""
        if muted:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.touch()
        else:
            self._path.unlink(missing_ok=True)
