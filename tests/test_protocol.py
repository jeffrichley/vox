import json
from pathlib import Path
from typing import Any

import pytest

from tests.helpers import DaemonThread
from vox import client
from vox.connection import Endpoint
from vox.daemon import OPERATIONS, Daemon, operation
from vox.protocol import ErrorKind, ProtocolError, Reply


def send_line(home: Path, line: bytes) -> dict[str, Any]:
    with Endpoint.for_home(home).connect() as sock:
        sock.sendall(line + b"\n")
        reply: dict[str, Any] = json.loads(sock.makefile("rb").readline())
    return reply


@pytest.mark.parametrize(
    "line",
    [b"not json", b'{"op": 5}', b'{"protocol": 1, "op": "nope"}'],
    ids=["garbage", "wrong type", "unknown operation"],
)
def test_a_bad_request_gets_invalid_request_with_a_fix_it_message(
    daemon: DaemonThread, vox_home: Path, line: bytes
) -> None:
    reply = send_line(vox_home, line)
    assert reply["protocol"] == 1
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "invalid_request"
    assert reply["error"]["message"]


def test_a_registered_operation_is_served_without_touching_the_core(
    daemon: DaemonThread, monkeypatch: pytest.MonkeyPatch
) -> None:
    class PingReply(Reply):
        pong: bool = True

    monkeypatch.setitem(OPERATIONS, "ping", OPERATIONS["status"])

    @operation("ping", reply=PingReply)
    async def ping(daemon: Daemon, args: dict[str, Any]) -> PingReply:  # noqa: ARG001
        return PingReply()

    assert client.call("ping")["pong"] is True


def test_an_operation_can_refuse_with_an_error_kind(
    daemon: DaemonThread, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(OPERATIONS, "boom", OPERATIONS["status"])

    @operation("boom", reply=Reply)
    async def boom(daemon: Daemon, args: dict[str, Any]) -> Reply:  # noqa: ARG001
        raise ProtocolError(ErrorKind.UNKNOWN_AGENT)

    with pytest.raises(ProtocolError) as caught:
        client.call("boom")
    assert caught.value.kind is ErrorKind.UNKNOWN_AGENT


def test_every_error_kind_has_a_fix_it_message() -> None:
    for kind in ErrorKind:
        assert ProtocolError(kind).message
