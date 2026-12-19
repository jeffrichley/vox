"""PROTOTYPE, throwaway. The Python Daemon inside vox.app.

Asks for the three permissions one at a time, then: hold right Shift, talk, let go -> paste.
Right Shift, so it can run next to the speak-loop prototype (right Command / right Option).
"""

import ctypes
import os
import plistlib
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path.home() / ".vox-app-prototype-wipe-me"
HOME.mkdir(exist_ok=True)
LOG = open(HOME / "daemon.log", "a", buffering=1)
MODEL = Path.home() / "Library/Caches/vox-prototype/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
RATE = 16000
R_SHIFT, R_SHIFT_BIT = 60, 0x4


def say(msg: str) -> None:
    print(msg)
    LOG.write(f"{time.strftime('%H:%M:%S')} {msg}\n")


def responsible() -> str:
    """The app macOS holds responsible for this process, whose permissions it uses."""
    lib = ctypes.CDLL(None)
    pid = lib.responsibility_get_pid_responsible_for_pid(os.getpid())
    buf = ctypes.create_string_buffer(4096)
    lib.proc_pidpath(pid, buf, 4096)
    return buf.value.decode()


PROBES = {
    "mic": "import AVFoundation as A; print(A.AVCaptureDevice.authorizationStatusForMediaType_(A.AVMediaTypeAudio) == 3)",
    "input monitoring": "import Quartz; print(bool(Quartz.CGPreflightListenEventAccess()))",
    # Even this check registers the app under Accessibility, switched off; macOS then answers
    # Input Monitoring from that, with no popup. So never check it before asking for the other.
    "accessibility": "import ApplicationServices as A; print(bool(A.AXIsProcessTrusted()))",
}


def granted(what: str) -> bool:
    """Asked from a fresh process: macOS may cache the answer in this one."""
    out = subprocess.run([sys.executable, "-I", "-B", "-c", PROBES[what]], capture_output=True, text=True)
    if out.returncode:
        say(out.stderr)
    return out.stdout.strip() == "True"


def wait_for(what: str) -> None:
    while not granted(what):
        time.sleep(1)


def ask_input_monitoring(Q) -> None:
    """Try each way to ask until macOS reacts: a popup on screen."""
    iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    iokit.IOHIDRequestAccess.restype = ctypes.c_bool

    def popups() -> list[str]:
        ws = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, Q.kCGNullWindowID)
        names = ("universalAccessAuthWarn", "UserNotificationCenter", "CoreServicesUIAgent")
        return [w["kCGWindowOwnerName"] for w in ws if w.get("kCGWindowOwnerName") in names]

    ways = {
        "Python, CGRequestListenEventAccess": Q.CGRequestListenEventAccess,
        "Python, IOHIDRequestAccess": lambda: iokit.IOHIDRequestAccess(1),
        "Python, making the event tap": lambda: Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly,
            Q.CGEventMaskBit(Q.kCGEventKeyDown), lambda *a: a[2], None),
        "the app, CGRequestListenEventAccess": lambda: print("@ask-input-monitoring"),
    }
    for name, ask in ways.items():
        result = ask()
        time.sleep(4)
        seen = popups()
        say(f"   asked by {name}: returned {bool(result)}, popup: {seen or 'none'}")
        if seen:
            return


def main() -> None:
    info = plistlib.loads((Path(__file__).parents[1] / "Info.plist").read_bytes())
    say(f"--- build {info['CFBundleShortVersionString']}, pid {os.getpid()}")
    say(f"python:      {sys.executable}")
    say(f"responsible: {responsible()}")
    t = time.perf_counter()
    import ApplicationServices as AS
    import AppKit
    import numpy as np
    import Quartz as Q
    import sherpa_onnx
    import sounddevice as sd

    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(MODEL / "encoder.int8.onnx"), decoder=str(MODEL / "decoder.int8.onnx"),
        joiner=str(MODEL / "joiner.int8.onnx"), tokens=str(MODEL / "tokens.txt"),
        model_type="nemo_transducer", num_threads=6)
    say(f"speech model loaded in {time.perf_counter() - t:.1f} s")

    frames: list = []

    def open_mic():
        s = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", latency="low",
                           callback=lambda d, *_: frames.append(d[:, 0].copy()))
        s.start()
        return s

    if granted("mic"):
        say("mic: already allowed")
    else:
        say("\nMICROPHONE: read the name in the popup, then Allow.")
        s = open_mic()
        wait_for("mic")
        s.abort(); s.close()
        say("   mic allowed")
    if (HOME / "ask-input-monitoring").exists():  # only to see its popup; see PROBES
        if granted("input monitoring"):
            say("input monitoring: already allowed")
        else:
            say("\nINPUT MONITORING: read the name in the popup.")
            ask_input_monitoring(Q)
            wait_for("input monitoring")
    if granted("accessibility"):
        say("accessibility: already allowed")
    else:
        say("\nACCESSIBILITY: read the name in the popup, click Open System Settings,\n"
            "   and turn on vox in the list. This window moves on by itself.")
        AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True})
        wait_for("accessibility")
        say(f"   accessibility allowed (this process sees it: {bool(AS.AXIsProcessTrusted())})")
    say(f"input monitoring, never asked for here: {granted('input monitoring')}")

    events: queue.Queue = queue.Queue()
    held = False

    def on_event(_proxy, kind, event, _info):
        nonlocal held
        if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
            Q.CGEventTapEnable(tap, True)
            return event
        code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
        if kind == Q.kCGEventKeyDown:
            if held:
                held = False
                events.put("cancel")
        elif code == R_SHIFT:
            down = bool(Q.CGEventGetFlags(event) & R_SHIFT_BIT)
            if down != held:
                held = down
                events.put("start" if down else "stop")
        return event

    tap = Q.CGEventTapCreate(
        Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly,
        Q.CGEventMaskBit(Q.kCGEventFlagsChanged) | Q.CGEventMaskBit(Q.kCGEventKeyDown),
        on_event, None)
    if not tap:
        say("hotkey refused in this process: restarting only the Daemon")
        time.sleep(2)
        sys.exit(75)

    def paste(text: str) -> None:  # the old clipboard is not restored here; speak-loop does that
        board = AppKit.NSPasteboard.generalPasteboard()
        board.clearContents()
        board.setString_forType_(text, AppKit.NSPasteboardTypeString)
        for down in (True, False):
            e = Q.CGEventCreateKeyboardEvent(None, 9, down)
            Q.CGEventSetFlags(e, Q.kCGEventFlagMaskCommand)
            Q.CGEventPost(Q.kCGHIDEventTap, e)

    def work() -> None:
        stream = None
        while True:
            kind = events.get()
            t0 = time.perf_counter()
            try:
                if kind == "start":
                    frames.clear()
                    stream = open_mic()
                    continue
                if not stream:
                    continue
                audio = np.concatenate(frames) if frames else np.zeros(0, np.float32)
                if kind == "stop" and len(audio) > RATE * 0.3:
                    st = rec.create_stream()
                    st.accept_waveform(RATE, audio)
                    rec.decode_stream(st)
                    text = st.result.text.strip()
                    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
                    if text:
                        paste(text)
                    say(f"{(time.perf_counter() - t0) * 1000:.0f} ms, peak {abs(audio).max():.3f}, "
                        f"into {app.localizedName() if app else '?'}: {text or '(heard nothing)'}")
                stream.abort(); stream.close()
                stream = None
            except Exception as e:  # say what broke and keep going
                stream = None
                say(f"{type(e).__name__}: {e}")

    src = Q.CFMachPortCreateRunLoopSource(None, tap, 0)
    Q.CFRunLoopAddSource(Q.CFRunLoopGetCurrent(), src, Q.kCFRunLoopDefaultMode)
    threading.Thread(target=work, daemon=True).start()
    say("\nREADY: click into another app, hold RIGHT SHIFT, talk, let go.")
    parent = os.getppid()
    while os.getppid() == parent:  # if the app dies, so does the Daemon
        Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, 0.5, False)


if __name__ == "__main__":
    main()
