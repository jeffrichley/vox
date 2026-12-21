"""The client every Surface uses to talk to the Daemon."""

import json
from typing import Any

from vox.connection import Endpoint, vox_home
from vox.protocol import ErrorKind, ProtocolError, Request

REPLY_TIMEOUT = 5.0


def call(op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send one request and return the reply; raises ProtocolError on an error reply."""
    request = Request(op=op, args=args or {})
    try:
        sock = Endpoint.for_home(vox_home()).connect()
    except (OSError, ValueError) as error:
        raise ProtocolError(ErrorKind.DAEMON_NOT_RUNNING) from error
    with sock:
        # An operation asked to `wait` is answered when something happens, not at once.
        sock.settimeout(None if (args or {}).get("wait") else REPLY_TIMEOUT)
        sock.sendall(request.model_dump_json().encode() + b"\n")
        data = sock.makefile("rb").readline()
    reply: dict[str, Any] = json.loads(data)
    if not reply["ok"]:
        refusal = ProtocolError(ErrorKind(reply["error"]["kind"]))
        refusal.message = reply["error"]["message"]  # the Daemon's, with its detail
        raise refusal
    return reply
