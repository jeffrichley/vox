"""Which voices vox speaks with, and which it never ships."""

from dataclasses import dataclass
from pathlib import Path

DEFAULT_VOICE = "anna"

BUNDLED = ("anna", "alba", "george", "michael", "vera")
"""Voices that come with the speech program; they play with nothing to download."""

DOWNLOADED = (
    "azelma",
    "bill_boerst",
    "caro_davy",
    "charles",
    "eponine",
    "eve",
    "fantine",
    "jane",
    "javert",
    "marius",
    "mary",
    "paul",
    "peter_yearsley",
    "stuart_bell",
)
"""Stock voices whose licence allows a paid product; fetched when the person picks one."""

NEVER_SHIPPED = ("cosette", "jean")
"""Voices from non-commercial sources: vox neither bundles nor offers them."""

CREDIT = (
    "Speech output uses Pocket TTS by Kyutai. The model and its voices are licensed "
    "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)."
)


class VoiceError(ValueError):
    """The voice asked for cannot be used."""


@dataclass(frozen=True)
class VoiceChoice:
    """What to speak with: a stock `name`, or the saved voice `file`."""

    name: str = DEFAULT_VOICE
    file: Path | None = None

    @property
    def spec(self) -> str:
        """The voice as the speech program takes it: a file path, else the name."""
        return str(self.file) if self.file else self.name

    @property
    def needs_download(self) -> bool:
        """Whether the voice must be fetched before its first play."""
        return self.file is None and self.name not in BUNDLED


def choose(name: str, file: str = "") -> VoiceChoice:
    """The voice the `[speaking]` settings point at; a voice file beats the name.

    Raises VoiceError for a voice vox never ships, an unknown name, or a missing file.
    """
    if file:
        path = Path(file).expanduser()
        if not path.is_file():
            raise VoiceError(f"The voice file `{file}` does not exist.")
        return VoiceChoice(file=path)
    key = name.strip().lower()
    if key in NEVER_SHIPPED:
        raise VoiceError(f"vox never ships the voice `{key}`.")
    if key not in (*BUNDLED, *DOWNLOADED):
        raise VoiceError(f"No voice is called `{name}`.")
    return VoiceChoice(name=key)
