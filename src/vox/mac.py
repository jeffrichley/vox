"""The Mac's keyboard, clipboard, key presses and screen output.

Every pyobjc import is inside the function that needs it, so this module imports on any
OS and only a Mac runs its methods. It needs only Microphone and Accessibility: the
keyboard is watched with a listen-only event tap (allowed under Accessibility) and the
paste key is posted with `CGEventPost` (also Accessibility).
"""

import json
import subprocess
import sys
import threading
from typing import Any

from vox.engine import NOTICE_SECONDS, AccessibilityPermissionError, Cue, KeyEvent

# macOS virtual key codes, by the names chords use (`vox.hotkeys.KNOWN_KEYS`, and the number keys).
KEY_CODES: dict[str, int] = {
    "left_command": 55,
    "right_command": 54,
    "left_shift": 56,
    "right_shift": 60,
    "left_option": 58,
    "right_option": 61,
    "left_control": 59,
    "right_control": 62,
    "space": 49,
    "f1": 122,
    "f2": 120,
    "f3": 99,
    "f4": 118,
    "f5": 96,
    "f6": 97,
    "f7": 98,
    "f8": 100,
    "f9": 101,
    "f10": 109,
    "f11": 103,
    "f12": 111,
    "1": 18,
    "2": 19,
    "3": 20,
    "4": 21,
    "5": 23,
    "6": 22,
    "7": 26,
    "8": 28,
    "9": 25,
}
# The device-dependent bit in an event's flags that says which side's modifier is down.
MODIFIER_BITS: dict[int, int] = {
    55: 0x8,
    54: 0x10,
    56: 0x2,
    60: 0x4,
    58: 0x20,
    61: 0x40,
    59: 0x1,
    62: 0x2000,
}
V_KEY = 9
RETURN_KEY = 36
SOUNDS = {Cue.START: "/System/Library/Sounds/Tink.aiff"}


def _key_name(code: int) -> str:
    for name, known in KEY_CODES.items():
        if known == code:
            return name
    return f"key_{code}"


class MacHotkeys:
    """Watches the keyboard with a listen-only event tap on its own thread."""

    def __init__(self) -> None:
        """Build a listener that is not listening yet."""
        self._running = False
        self._thread: threading.Thread | None = None

    def listen(self, on_key: KeyEvent) -> None:
        """Report key events to `on_key`; raises AccessibilityPermissionError."""
        import ApplicationServices  # noqa: PLC0415
        import Quartz  # noqa: PLC0415

        options = {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
        if not ApplicationServices.AXIsProcessTrustedWithOptions(options):
            raise AccessibilityPermissionError("Accessibility is not granted")

        tap: Any = None

        def callback(_proxy: Any, kind: int, event: Any, _refcon: Any) -> Any:  # noqa: ANN401
            if kind in (
                Quartz.kCGEventTapDisabledByTimeout,
                Quartz.kCGEventTapDisabledByUserInput,
            ):
                Quartz.CGEventTapEnable(tap, True)
                return event
            code = Quartz.CGEventGetIntegerValueField(
                event, Quartz.kCGKeyboardEventKeycode
            )
            if kind == Quartz.kCGEventFlagsChanged:
                bit = MODIFIER_BITS.get(code)
                if bit is None:
                    return event
                down = bool(Quartz.CGEventGetFlags(event) & bit)
            else:
                down = kind == Quartz.kCGEventKeyDown
            on_key(_key_name(code), down)
            return event

        mask = (
            Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged)
            | Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
            | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp)
        )
        tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionListenOnly,
            mask,
            callback,
            None,
        )
        if tap is None:
            raise AccessibilityPermissionError("the keyboard could not be watched")
        source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        self._running = True

        def run() -> None:
            Quartz.CFRunLoopAddSource(
                Quartz.CFRunLoopGetCurrent(), source, Quartz.kCFRunLoopDefaultMode
            )
            Quartz.CGEventTapEnable(tap, True)
            while self._running:
                Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.25, False)

        self._thread = threading.Thread(target=run, name="vox-hotkeys", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop listening."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None


class MacClipboard:
    """The general pasteboard, every type of every item."""

    def snapshot(self) -> object:
        """What is on the clipboard, as (type, data) pairs per item."""
        import AppKit  # noqa: PLC0415

        board = AppKit.NSPasteboard.generalPasteboard()
        return [
            [(kind, item.dataForType_(kind)) for kind in item.types()]
            for item in board.pasteboardItems() or []
        ]

    def put_text(self, text: str) -> int:
        """Replace the clipboard with `text`; returns the change count."""
        import AppKit  # noqa: PLC0415

        board = AppKit.NSPasteboard.generalPasteboard()
        board.clearContents()
        board.setString_forType_(text, AppKit.NSPasteboardTypeString)
        return int(board.changeCount())

    def restore(self, snapshot: object) -> None:
        """Put a `snapshot` back."""
        import AppKit  # noqa: PLC0415

        board = AppKit.NSPasteboard.generalPasteboard()
        items = []
        for saved in snapshot:  # type: ignore[attr-defined]
            item = AppKit.NSPasteboardItem.alloc().init()
            for kind, data in saved:
                if data is not None:
                    item.setData_forType_(data, kind)
            items.append(item)
        board.clearContents()
        if items:
            board.writeObjects_(items)

    def change_count(self) -> int:
        """Counts every change to the clipboard."""
        import AppKit  # noqa: PLC0415

        return int(AppKit.NSPasteboard.generalPasteboard().changeCount())


class MacKeystrokes:
    """Posts key presses to whatever app has focus."""

    def press_paste(self) -> None:
        """Press Command-V."""
        import Quartz  # noqa: PLC0415

        self._press(V_KEY, Quartz.kCGEventFlagMaskCommand)

    def press_enter(self) -> None:
        """Press Return."""
        self._press(RETURN_KEY, 0)

    def _press(self, code: int, flags: int) -> None:
        import Quartz  # noqa: PLC0415

        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            # Set the flags outright so a modifier still held from the hotkey is not added.
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def _run_quietly(command: list[str]) -> None:
    threading.Thread(
        target=lambda: subprocess.run(command, capture_output=True, check=False),
        daemon=True,
    ).start()


class MacDisplay:
    """Draws on screen through a helper process, and plays sounds and notifications.

    AppKit wants its own main thread, which the Daemon's is busy with, so the panel
    lives in a child process (`vox.mac_panel`) told what to show by JSON lines.
    """

    def __init__(self) -> None:
        """Build a display; the helper starts the first time something is shown."""
        self._lock = threading.Lock()
        self._panel: subprocess.Popen[str] | None = None

    def indicator(self, live: bool) -> None:
        """Show or hide the recording indicator."""
        self._send({"op": "indicator", "live": live})

    def label(self, text: str | None, detail: str | None = None) -> None:
        """Show who the next Dictation goes to; None clears it."""
        self._send({"op": "label", "text": text, "detail": detail})

    def notice(self, text: str, seconds: float = NOTICE_SECONDS) -> None:
        """Show `text` for `seconds`."""
        self._send({"op": "notice", "text": text, "seconds": seconds})

    def notify(self, title: str, text: str) -> None:
        """Post a notification."""
        script = (
            "on run a\n"
            "display notification (item 2 of a) with title (item 1 of a)\n"
            "end run"
        )
        _run_quietly(["osascript", "-e", script, title, text])

    def play(self, cue: Cue) -> None:
        """Play the sound for `cue`."""
        _run_quietly(["afplay", SOUNDS[cue]])

    def close(self) -> None:
        """Take the panel down."""
        with self._lock:
            panel, self._panel = self._panel, None
        if panel and panel.stdin:
            panel.stdin.close()
            try:
                panel.wait(timeout=2)
            except subprocess.TimeoutExpired:
                panel.kill()

    def _send(self, message: dict[str, Any]) -> None:
        with self._lock:
            if self._panel is None or self._panel.poll() is not None:
                self._panel = subprocess.Popen(
                    [sys.executable, "-m", "vox.mac_panel"],
                    stdin=subprocess.PIPE,
                    text=True,
                )
            try:
                assert self._panel.stdin
                self._panel.stdin.write(json.dumps(message) + "\n")
                self._panel.stdin.flush()
            except (BrokenPipeError, OSError):
                self._panel = None  # the next call starts a fresh one


def mac_front_pid() -> int | None:
    """The process ID of the app in front, if the Mac says."""
    import AppKit  # noqa: PLC0415

    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    return int(app.processIdentifier()) if app else None


def mac_front_bundle() -> str | None:
    """The bundle ID of the app in front, if the Mac says."""
    import AppKit  # noqa: PLC0415

    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    bundle = app.bundleIdentifier() if app else None
    return str(bundle) if bundle else None
