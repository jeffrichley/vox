"""Ask a terminal's command-line tool a question, briefly."""

import subprocess

QUERY_SECONDS = 0.3
"""How long a query may take: the agent keys wait on it (spec: at most 100 ms of lookup)."""


def run_query(command: list[str]) -> str | None:
    """The output of `command`, or None if it is missing, fails or is too slow."""
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=QUERY_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None
