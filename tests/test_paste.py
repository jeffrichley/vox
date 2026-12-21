from dataclasses import dataclass, field

from vox.paste import ClipboardPaste


@dataclass
class FakeClipboard:
    content: str = "what I copied"
    changes: int = 0
    log: list[str] = field(default_factory=list)

    def snapshot(self) -> object:
        return self.content

    def put_text(self, text: str) -> int:
        self.content = text
        self.changes += 1
        self.log.append(f"put {text}")
        return self.changes

    def restore(self, snapshot: object) -> None:
        self.content = str(snapshot)
        self.changes += 1
        self.log.append("restore")

    def change_count(self) -> int:
        return self.changes


@dataclass
class FakeKeystrokes:
    clipboard: FakeClipboard
    log: list[str]

    def press_paste(self) -> None:
        self.log.append(f"paste-key sees {self.clipboard.content}")

    def press_enter(self) -> None:
        self.log.append("enter")


def build() -> tuple[
    ClipboardPaste, FakeClipboard, list[str], list[tuple[float, object]]
]:
    clipboard, log = FakeClipboard(), []
    clipboard.log = log
    later: list[tuple[float, object]] = []
    paste = ClipboardPaste(
        clipboard,
        FakeKeystrokes(clipboard, log),
        pause=lambda _seconds: None,
        schedule=lambda seconds, fn: later.append((seconds, fn)),
    )
    return paste, clipboard, log, later


def test_the_paste_key_sees_the_text_not_the_old_clipboard() -> None:
    paste, _, log, _ = build()
    paste.paste("hello")
    assert "paste-key sees hello" in log


def test_the_previous_clipboard_is_restored_after_the_paste() -> None:
    paste, clipboard, _, later = build()
    paste.paste("hello")
    assert clipboard.content == "hello"  # not yet: the app must read it first
    later[0][1]()  # type: ignore[operator]
    assert clipboard.content == "what I copied"


def test_a_clipboard_the_person_changed_meanwhile_is_left_alone() -> None:
    paste, clipboard, _, later = build()
    paste.paste("hello")
    clipboard.put_text("copied in the meantime")
    later[0][1]()  # type: ignore[operator]
    assert clipboard.content == "copied in the meantime"


def test_enter_is_pressed_after_the_paste_only_when_asked() -> None:
    paste, _, log, _ = build()
    paste.paste("hello", enter=True)
    assert log[-1] == "enter"
    paste.paste("again")
    assert log.count("enter") == 1
