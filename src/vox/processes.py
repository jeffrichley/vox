"""The machine's process tree, read with `ps`."""

import subprocess
import sys

_MAX_DEPTH = 64


class PsProcesses:
    """Walks a process's parents with `ps`; where `ps` is missing, a process stands alone."""

    def lineage(self, pid: int) -> list[int]:
        """`pid` then its parents up to the root, at most 64 deep."""
        chain = [pid]
        if sys.platform == "win32":
            return chain
        while len(chain) < _MAX_DEPTH:
            try:
                out = subprocess.run(
                    ["ps", "-o", "ppid=", "-p", str(chain[-1])],
                    capture_output=True,
                    text=True,
                    timeout=1,
                    check=False,
                ).stdout.strip()
                parent = int(out)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                break
            if parent <= 1 or parent in chain:
                break
            chain.append(parent)
        return chain
