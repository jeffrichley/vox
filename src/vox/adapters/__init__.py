"""The Harness adapters vox ships; adding one is one line in `default_harnesses`."""

from vox.adapters.codex import CodexAdapter
from vox.engine import HarnessAdapter


def default_harnesses() -> list[HarnessAdapter]:
    """Every Harness adapter the real Engine starts with."""
    return [
        CodexAdapter(),
    ]
