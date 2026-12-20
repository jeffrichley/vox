"""PROTOTYPE, throwaway. A small label near the bottom of the screen: who gets your words, who speaks."""

import time


class Hud:
    """show() and hide() work from any thread; draw() must run on the main thread, often."""

    def __init__(self) -> None:
        self.want: tuple[str, str] | None = None
        self.until = float("inf")
        self.drawn: tuple[str, str] | None = None
        self.panel = None

    def show(self, big: str, small: str = "", seconds: float | None = None) -> None:
        self.until = time.monotonic() + seconds if seconds else float("inf")
        self.want = (big, small)

    def hide(self) -> None:
        self.want = None

    def draw(self) -> None:
        if self.want and time.monotonic() > self.until:
            self.want = None
        want = self.want
        if want == self.drawn:
            return
        self.drawn = want
        import AppKit as K

        if not self.panel:
            K.NSApplication.sharedApplication().setActivationPolicy_(K.NSApplicationActivationPolicyAccessory)
            style = K.NSWindowStyleMaskBorderless | K.NSWindowStyleMaskNonactivatingPanel
            self.panel = K.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                ((0, 0), (10, 10)), style, K.NSBackingStoreBuffered, False)
            self.panel.setLevel_(K.NSStatusWindowLevel)
            self.panel.setOpaque_(False)
            self.panel.setBackgroundColor_(K.NSColor.clearColor())
            self.panel.setIgnoresMouseEvents_(True)
            self.panel.setHidesOnDeactivate_(False)
            self.panel.setCollectionBehavior_(K.NSWindowCollectionBehaviorCanJoinAllSpaces
                                              | K.NSWindowCollectionBehaviorFullScreenAuxiliary)
            box = self.panel.contentView()
            box.setWantsLayer_(True)
            box.layer().setBackgroundColor_(K.NSColor.colorWithWhite_alpha_(0.08, 0.92).CGColor())
            box.layer().setCornerRadius_(14)
            self.label = K.NSTextField.labelWithString_("")
            self.label.setMaximumNumberOfLines_(0)
            box.addSubview_(self.label)
        if not want:
            self.panel.orderOut_(None)
            return
        text = K.NSMutableAttributedString.alloc().init()
        for part, size, shade in ((want[0], 22, 1.0), ("\n" + want[1] if want[1] else "", 14, 0.7)):
            text.appendAttributedString_(K.NSAttributedString.alloc().initWithString_attributes_(part, {
                K.NSFontAttributeName: K.NSFont.systemFontOfSize_weight_(size, K.NSFontWeightMedium),
                K.NSForegroundColorAttributeName: K.NSColor.colorWithWhite_alpha_(1, shade)}))
        self.label.setAttributedStringValue_(text)
        size = self.label.cell().cellSizeForBounds_(((0, 0), (680, 600)))
        w, h = size.width + 44, size.height + 28
        mouse = K.NSEvent.mouseLocation()
        screen = next((s for s in K.NSScreen.screens() if K.NSPointInRect(mouse, s.frame())), K.NSScreen.mainScreen())
        f = screen.visibleFrame()
        self.panel.setFrame_display_(((f.origin.x + (f.size.width - w) / 2, f.origin.y + 70), (w, h)), True)
        self.label.setFrame_(((22, 14), (size.width, size.height)))
        self.panel.orderFrontRegardless()
        self.panel.displayIfNeeded()
        K.CATransaction.flush() if hasattr(K, "CATransaction") else None
