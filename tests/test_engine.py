import logging

import pytest

from vox.engine import NoDisplay


def test_without_a_screen_a_notice_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="vox.engine"):
        NoDisplay().notice("hello")
    assert "hello" in caplog.text
