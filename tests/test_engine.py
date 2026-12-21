import subprocess
import sys

import pytest

from vox.engine import SystemNotifier


def test_the_notifier_hands_the_text_to_osascript_on_a_mac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_: calls.append(cmd),  # type: ignore[arg-type]
    )
    SystemNotifier().notify("Travel set voice → alba")
    assert calls[0][0] == "osascript"
    assert calls[0][-1] == "Travel set voice → alba"


def test_the_notifier_only_logs_off_a_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        subprocess, "run", lambda *_a, **_k: pytest.fail("ran a command")
    )
    SystemNotifier().notify("hello")
