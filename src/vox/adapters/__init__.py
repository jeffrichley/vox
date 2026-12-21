"""The Harness adapters, one module each."""

from vox.adapters.claude_code import ClaudeCodeAdapter
from vox.engine import HarnessAdapter


def default_harnesses() -> list[HarnessAdapter]:
    """Every Harness adapter the real Engine runs; adding one is one line here."""
    return [
        ClaudeCodeAdapter(),
    ]
