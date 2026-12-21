"""Harness adapters, one module each; `HARNESS_ADAPTERS` is the one list the Engine reads."""

from collections.abc import Callable

from vox.adapters.copilot import CopilotAdapter
from vox.adapters.cursor import CursorAdapter
from vox.engine import HarnessAdapter

HARNESS_ADAPTERS: list[Callable[[], HarnessAdapter]] = [
    CopilotAdapter,
    CursorAdapter,
]
"""Add an adapter by adding its class here."""
