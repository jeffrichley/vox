"""The local connection: newline-delimited JSON, one request line, one reply line.

Language-neutral (plain JSON text, no Python serialization) and local-only: a Unix
socket in the vox home (mode 0600) where the OS has them, otherwise TCP on 127.0.0.1
with the port written to a file. The socket is private in v1; the public contract is
`vox --json` and MCP.
"""

import asyncio
import contextlib
import os
import socket
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

HANDLER = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


def vox_home() -> Path:
    """Where the Daemon keeps its endpoint: `$VOX_HOME`, else `~/.vox`."""
    configured = os.environ.get("VOX_HOME")
    return Path(configured) if configured else Path.home() / ".vox"


class AlreadyListeningError(Exception):
    """Another Daemon is already answering on this endpoint."""


@dataclass(frozen=True)
class Endpoint:
    """Where the Daemon listens and Surfaces connect."""

    path: Path
    tcp: bool

    @classmethod
    def for_home(cls, home: Path) -> "Endpoint":
        """The endpoint for a vox home on this platform."""
        tcp = sys.platform == "win32"
        return cls(path=home / ("daemon.port" if tcp else "daemon.sock"), tcp=tcp)

    def connect(self, timeout: float = 5.0) -> socket.socket:
        """Open a client connection; raises OSError if nothing is listening."""
        if self.tcp or sys.platform == "win32":
            port = int(self.path.read_text().strip())
            return socket.create_connection(("127.0.0.1", port), timeout=timeout)
        return self._connect_unix(timeout)

    def _connect_unix(self, timeout: float) -> socket.socket:
        if sys.platform == "win32":  # pragma: no cover - Windows has no Unix sockets
            raise OSError("no Unix sockets on Windows")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(str(self.path))
        except OSError:
            sock.close()
            raise
        return sock

    def is_listening(self) -> bool:
        """Whether a Daemon answers on this endpoint right now."""
        try:
            self.connect(timeout=1.0).close()
        except (OSError, ValueError):
            return False
        return True

    async def listen(self, handler: HANDLER) -> asyncio.Server:
        """Start listening; raises AlreadyListeningError if a Daemon already is."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.is_listening():
            raise AlreadyListeningError(str(self.path))
        self.path.unlink(missing_ok=True)  # stale: nothing answered
        if self.tcp or sys.platform == "win32":
            server = await asyncio.start_server(handler, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            self.path.write_text(str(port))
            return server
        return await self._listen_unix(handler)

    async def _listen_unix(self, handler: HANDLER) -> asyncio.Server:
        if sys.platform == "win32":  # pragma: no cover - Windows has no Unix sockets
            raise OSError("no Unix sockets on Windows")
        server = await asyncio.start_unix_server(handler, str(self.path))
        self.path.chmod(0o600)
        return server

    def cleanup(self) -> None:
        """Remove the endpoint file on the way out."""
        with contextlib.suppress(OSError):
            self.path.unlink(missing_ok=True)
