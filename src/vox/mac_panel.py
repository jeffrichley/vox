"""The on-screen panel, run as a helper process: `python -m vox.mac_panel`.

Reads JSON lines from stdin (see `vox.mac.MacDisplay`) and draws one small floating
panel, bottom centre of the screen the mouse is on, that never takes focus or clicks.
It shows, top to bottom: the recording indicator, the target label, a notice. The
panel hides itself when none of them has anything to show, and the process ends when
stdin closes.
"""

import json
import sys
import threading
from typing import Any


class PanelState:
    """What the panel should show; drawing is separate so this stays plain."""

    def __init__(self) -> None:
        """Start with nothing to show."""
        self.live = False
        self.label: tuple[str, str | None] | None = None
        self.notice: str | None = None

    def apply(self, message: dict[str, Any]) -> None:
        """Take one message from the Daemon."""
        match message["op"]:
            case "indicator":
                self.live = bool(message["live"])
            case "label":
                text = message["text"]
                self.label = (text, message.get("detail")) if text else None
            case "notice":
                self.notice = message["text"]
            case "notice_over":
                self.notice = None

    def lines(self) -> list[tuple[str, str]]:
        """The (kind, text) lines to draw."""
        lines: list[tuple[str, str]] = []
        if self.live:
            lines.append(("live", "● Listening"))
        if self.label:
            lines.append(("big", self.label[0]))
            if self.label[1]:
                lines.append(("small", self.label[1]))
        if self.notice:
            lines.append(("small", self.notice))
        return lines


class Panel:
    """The floating window and its drawing; AppKit calls stay on the main thread."""

    def __init__(self) -> None:
        """Build the window, hidden."""
        import AppKit  # noqa: PLC0415
        import Quartz  # noqa: PLC0415

        self._ak = AppKit
        self.state = PanelState()
        self.panel = (
            AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                ((0, 0), (300, 40)),
                AppKit.NSWindowStyleMaskBorderless
                | AppKit.NSWindowStyleMaskNonactivatingPanel,
                AppKit.NSBackingStoreBuffered,
                False,
            )
        )
        self.panel.setLevel_(AppKit.NSStatusWindowLevel)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(AppKit.NSColor.clearColor())
        self.panel.setIgnoresMouseEvents_(True)
        self.panel.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
        )
        self.field = AppKit.NSTextField.alloc().initWithFrame_(((14, 8), (272, 24)))
        self.field.setEditable_(False)
        self.field.setBordered_(False)
        self.field.setDrawsBackground_(False)
        self.field.setSelectable_(False)
        content = self.panel.contentView()
        content.setWantsLayer_(True)
        content.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.08, 0.92))
        content.layer().setCornerRadius_(14)
        content.addSubview_(self.field)

    def _styled(self, kind: str, text: str) -> Any:  # noqa: ANN401
        ak = self._ak
        sizes = {"live": 16, "big": 22, "small": 14}
        color = (
            ak.NSColor.systemRedColor() if kind == "live" else ak.NSColor.whiteColor()
        )
        return ak.NSAttributedString.alloc().initWithString_attributes_(
            text + "\n",
            {
                ak.NSFontAttributeName: ak.NSFont.systemFontOfSize_(sizes[kind]),
                ak.NSForegroundColorAttributeName: color,
            },
        )

    def draw(self) -> None:
        """Show what the state says, or hide the panel if it says nothing."""
        lines = self.state.lines()
        if not lines:
            self.panel.orderOut_(None)
            return
        text = self._ak.NSMutableAttributedString.alloc().init()
        for kind, line in lines:
            text.appendAttributedString_(self._styled(kind, line))
        self.field.setAttributedStringValue_(text)
        size = self.field.cell().cellSizeForBounds_(((0, 0), (560, 10_000)))
        width, height = size.width + 4, size.height
        self.field.setFrame_(((14, 10), (width, height)))
        self._place(width + 28, height + 20)
        self.panel.orderFrontRegardless()

    def _place(self, width: float, height: float) -> None:
        ak = self._ak
        mouse = ak.NSEvent.mouseLocation()
        screen = next(
            (
                s
                for s in ak.NSScreen.screens()
                if ak.NSMouseInRect(mouse, s.frame(), False)
            ),
            ak.NSScreen.mainScreen(),
        )
        area = screen.visibleFrame()
        x = area.origin.x + (area.size.width - width) / 2
        self.panel.setFrame_display_(((x, area.origin.y + 70), (width, height)), True)

    def handle(self, message: dict[str, Any]) -> None:
        """Apply `message` and redraw; a notice also schedules its own end."""
        from PyObjCTools import AppHelper  # noqa: PLC0415

        self.state.apply(message)
        if message["op"] == "notice":
            expire = threading.Timer(
                float(message["seconds"]),
                lambda: AppHelper.callAfter(self.handle, {"op": "notice_over"}),
            )
            expire.daemon = True
            expire.start()
        self.draw()


def main() -> None:
    """Run the panel until stdin closes."""
    import AppKit  # noqa: PLC0415
    from PyObjCTools import AppHelper  # noqa: PLC0415

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    panel = Panel()

    def read_stdin() -> None:
        for line in sys.stdin:
            AppHelper.callAfter(panel.handle, json.loads(line))
        AppHelper.callAfter(app.terminate_, None)  # the Daemon is gone

    threading.Thread(target=read_stdin, daemon=True).start()
    AppHelper.runEventLoop()


if __name__ == "__main__":
    main()
