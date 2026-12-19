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


PROBE = """
import Quartz as Q, ApplicationServices as AS, AVFoundation as AV
print(AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio) == 3,
      bool(Q.CGPreflightListenEventAccess()), bool(AS.AXIsProcessTrusted()))
"""


def granted() -> tuple[bool, bool, bool]:
    """(mic, input monitoring, accessibility), from a fresh process: macOS may cache in this one."""
    out = subprocess.run([sys.executable, "-I", "-B", "-c", PROBE], capture_output=True, text=True)
    if out.returncode:
        say(out.stderr)
    return tuple(w == "True" for w in out.stdout.split())


def wait_for(index: int) -> None:
    while not granted()[index]:
        time.sleep(1)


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

    had = granted()
    say(f"already allowed at start: mic={had[0]} input-monitoring={had[1]} accessibility={had[2]}")
    frames: list = []

    def open_mic():
        s = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", latency="low",
                           callback=lambda d, *_: frames.append(d[:, 0].copy()))
        s.start()
        return s

    if not had[0]:
        say("\n1 of 3: MICROPHONE. Read the name in the prompt, then Allow.")
        s = open_mic()
        wait_for(0)
        s.abort(); s.close()
        say("   mic allowed")
    if not had[1]:
        say("\n2 of 3: INPUT MONITORING (hotkey). Read the name in the prompt and in the Settings\n"
            "   list, then turn it on. If macOS offers Quit & Reopen, take it.")
        Q.CGRequestListenEventAccess()
        wait_for(1)
        say(f"   input monitoring allowed (this process sees it: {bool(Q.CGPreflightListenEventAccess())})")
    if not had[2]:
        say("\n3 of 3: ACCESSIBILITY (paste). Same again.")
        AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True})
        wait_for(2)
        say(f"   accessibility allowed (this process sees it: {bool(AS.AXIsProcessTrusted())})")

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
