import os
import sys

import pytest

from vox.engine import AccessibilityPermissionError
from vox.hotkeys import KNOWN_KEYS, NUMBER_KEYS

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the Mac's keyboard and clipboard are tested on a Mac",
)


def test_every_key_a_chord_can_name_has_a_mac_key_code() -> None:
    from vox.mac import KEY_CODES

    assert set(KEY_CODES) == KNOWN_KEYS | NUMBER_KEYS


@pytest.mark.skipif(
    not (os.environ.get("CI") or os.environ.get("VOX_TEST_REAL_CLIPBOARD") == "1"),
    reason="borrows the real clipboard: runs on CI, or locally with VOX_TEST_REAL_CLIPBOARD=1",
)
def test_the_mac_clipboard_gives_back_what_it_borrowed() -> None:
    from vox.mac import MacClipboard

    clipboard = MacClipboard()
    before = clipboard.snapshot()
    count = clipboard.put_text("vox test text")
    assert clipboard.change_count() == count
    clipboard.restore(before)
    assert clipboard.snapshot() == before


def test_the_mac_keyboard_listens_or_refuses_with_a_permission_error() -> None:
    from vox.mac import MacHotkeys

    hotkeys = MacHotkeys()
    try:
        hotkeys.listen(lambda _key, _down: None)
    except AccessibilityPermissionError:
        return  # a runner without Accessibility refuses, as the Daemon expects
    hotkeys.stop()


def test_the_mac_names_the_front_app_by_process_id() -> None:
    from vox.mac import mac_front_pid

    pid = mac_front_pid()
    assert pid is None or pid > 0


def test_the_mac_names_the_front_app_by_bundle_id() -> None:
    from vox.mac import mac_front_bundle

    bundle = mac_front_bundle()
    assert bundle is None or "." in bundle
