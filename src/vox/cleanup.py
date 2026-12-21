"""Deterministic cleanup of a Dictation's text: filler words out, the word list in.

No LLM. The model's punctuation is kept; only fillers and the punctuation that
belongs to them go. The word list is data in its own file, one entry per line (a word
or a phrase; blank lines and `#` comments are skipped). Any heard casing of an entry
is written exactly as listed.
"""

import re
from collections.abc import Callable
from pathlib import Path

WORD_LIST_FILE = "words.txt"
"""The word list's file name, beside the settings file unless `engine.word_list_path`."""

_FILLER = re.compile(
    r"(?<![\w'])(?:u+m+|u+h+|e+r+m+|h+m+|m+h?m+)(?![\w'])\s*,?", re.IGNORECASE
)
_SPACE_BEFORE_MARK = re.compile(r"\s+([,.;:!?])")
_COMMA_BEFORE_STOP = re.compile(r",\s*([.?!])")


def strip_fillers(text: str) -> str:
    """`text` without filler words (um, uh, erm, hmm), its other punctuation kept."""
    stripped = _FILLER.sub("", text)
    stripped = _SPACE_BEFORE_MARK.sub(r"\1", stripped)
    stripped = _COMMA_BEFORE_STOP.sub(r"\1", stripped)
    stripped = re.sub(r"\s{2,}", " ", stripped).strip()
    if stripped != text.strip() and text[:1].isupper():
        stripped = stripped[:1].upper() + stripped[1:]
    return stripped


def read_word_list(path: Path) -> list[str]:
    """The entries in the word list file at `path`; none if it is missing."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries = (line.strip() for line in lines)
    return [entry for entry in entries if entry and not entry.startswith("#")]


def _literal(word: str) -> Callable[[re.Match[str]], str]:
    return lambda _match: word


def apply_word_list(text: str, words: list[str]) -> str:
    """`text` with each listed word written exactly as listed, whatever its casing."""
    for word in sorted(set(words), key=len, reverse=True):
        pattern = r"\s+".join(re.escape(part) for part in word.split())
        text = re.sub(
            rf"(?<!\w){pattern}(?!\w)", _literal(word), text, flags=re.IGNORECASE
        )
    return text


def clean(text: str, *, words: list[str], fillers: bool) -> str:
    """Cleanup of `text`: fillers stripped if `fillers`, then `words` applied."""
    if fillers:
        text = strip_fillers(text)
    return apply_word_list(text, words)
