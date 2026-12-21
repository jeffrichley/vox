"""The Harness adapters, one module each, listed in one place."""

from vox.adapters.copilot import CopilotAdapter
from vox.adapters.cursor import CursorAdapter
from vox.adapters.opencode import OpenCodeAdapter
from vox.engine import HarnessAdapter


def harness_adapters() -> list[HarnessAdapter]:
    """Every Harness adapter vox ships; adding one is one line here."""
    return [OpenCodeAdapter(), CopilotAdapter(), CursorAdapter()]
