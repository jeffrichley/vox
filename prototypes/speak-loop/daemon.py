#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["numpy", "sherpa-onnx", "sounddevice", "pyobjc-framework-Quartz", "pyobjc-framework-Cocoa", "pyobjc-framework-ApplicationServices"]
# ///
"""PROTOTYPE, throwaway. Question: does speak -> Claude Code feel right, under 500 ms?

Hold a key, talk, let go:
  right Command                 paste at the cursor
  right Option                  paste, then Enter
  right Command + right Option  to the agent's Inbox (answers the oldest Question)
Pressing any other key while holding cancels the Dictation.
"""

import json
import os
import queue
import re
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from importlib.machinery import SourceFileLoader
from pathlib import Path

import numpy as np
import sherpa_onnx
import sounddevice as sd

sys.dont_write_bytecode = True
vox = SourceFileLoader("voxcli", str(Path(__file__).parent / "plugin/bin/vox")).load_module()

CACHE = Path.home() / "Library/Caches/vox-prototype"
MODEL = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL}.tar.bz2"
RATE = 16000
# --mic NAME picks a mic by part of its name; otherwise the Mac's default
MIC = sys.argv[sys.argv.index("--mic") + 1] if "--mic" in sys.argv else None
R_CMD, R_OPT = 54, 61  # macOS key codes
# Device-specific modifier bits: which physical key is down, not just "a Command key".
BITS = {R_CMD: 0x10, R_OPT: 0x40}
FILLERS = re.compile(r"\b(?:um+|uh+|erm+)\b[,.]?\s*", re.IGNORECASE)
GREEN, RED, YELLOW, DIM, OFF = "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m"


def load_model() -> sherpa_onnx.OfflineRecognizer:
    d = Path(os.environ.get("VOX_PROTO_MODEL", CACHE / MODEL))
    if not d.exists():
        print("downloading the speech model once (488 MB)...")
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp, _ = urllib.request.urlretrieve(URL)
        with tarfile.open(tmp) as t:
            t.extractall(CACHE, filter="data")
        os.unlink(tmp)
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
        joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"),
        model_type="nemo_transducer", num_threads=6,
    )
    transcribe(rec, np.zeros(RATE, dtype=np.float32))  # warm up
    return rec


def transcribe(rec: sherpa_onnx.OfflineRecognizer, audio: np.ndarray) -> str:
    s = rec.create_stream()
    s.accept_waveform(RATE, audio)
    rec.decode_stream(s)
    text = FILLERS.sub("", s.result.text).strip()
    return text[:1].upper() + text[1:]


def bench(rec: sherpa_onnx.OfflineRecognizer) -> None:
    """Speech-to-text only, on synthetic speech: no mic, no paste."""
    import tempfile
    import wave

    line = "Refactor the daemon so the inbox survives a restart, then run the tests and tell me what broke. "
    for n in (1, 3, 6):
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            subprocess.run(["say", "-o", f.name, f"--data-format=LEI16@{RATE}", line * n], check=True)
            with wave.open(f.name) as w:
                audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        times = []
        for _ in range(15):
            t = time.perf_counter()
            text = transcribe(rec, audio)
            times.append((time.perf_counter() - t) * 1000)
        print(f"{len(audio) / RATE:5.1f} s clip: median {np.median(times):.0f} ms, max {max(times):.0f}")
    print(f"  heard: {text[:110]}")


class Daemon:
    def __init__(self, rec: sherpa_onnx.OfflineRecognizer) -> None:
        self.rec = rec
        self.events: queue.Queue = queue.Queue()
        self.held: set[int] = set()
        self.used: set[int] = set()  # every hotkey touched during this Dictation
        self.frames: list[np.ndarray] = []
        self.stream: sd.InputStream | None = None
        self.seen_questions: set[str] = set()

    # --- hotkey (main thread; must return fast, so it only queues) ---
    def on_event(self, _proxy, kind, event, _info):
        import Quartz as Q

        if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
            Q.CGEventTapEnable(self.tap, True)
            return event
        code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
        now = time.perf_counter()
        if kind == Q.kCGEventKeyDown:
            if self.held:
                self.held.clear()
                self.events.put(("cancel", now, None))
            return event
        if code not in BITS:
            return event
        if Q.CGEventGetFlags(event) & BITS[code]:
            if not self.held:
                self.used = set()
                self.events.put(("start", now, None))
            self.held.add(code)
            self.used.add(code)
        elif code in self.held:
            self.held.discard(code)
            if not self.held:
                self.events.put(("stop", now, frozenset(self.used)))
        return event

    # --- worker thread ---
    def work(self) -> None:
        while True:
            try:
                kind, at, used = self.events.get(timeout=0.2)
            except queue.Empty:
                self.show_questions()
                continue
            try:
                if kind == "start":
                    self.start(at)
                elif kind == "cancel":
                    self.close_mic()
                    print(f"\r{DIM}cancelled{OFF}          ")
                elif self.stream:
                    self.finish(at, used)
                    self.close_mic()  # ~120 ms, so after the paste, not before
            except Exception as e:  # a prototype keeps running and says what broke
                self.close_mic()
                print(f"{RED}{type(e).__name__}: {e}{OFF}")

    def start(self, at: float) -> None:
        try:
            self.open_mic(at)
        except sd.PortAudioError:  # the mic changed or the Mac slept: look again, once
            self.stream = None
            sd._terminate()
            sd._initialize()
            self.open_mic(at)

    def open_mic(self, at: float) -> None:
        self.frames = []
        hearing = False

        def on_audio(data: np.ndarray, *_: object) -> None:
            nonlocal hearing
            self.frames.append(data[:, 0].copy())
            if not hearing and data.any():  # a Bluetooth mic sends pure zeros at first
                hearing = True
                print(f"\r{GREEN}● talk now{OFF}   ", end="", flush=True)

        self.stream = sd.InputStream(
            device=MIC,
            samplerate=RATE, channels=1, dtype="float32", latency="low", blocksize=160,
            callback=on_audio,
        )
        self.stream.start()
        self.mic_open_ms = (time.perf_counter() - at) * 1000
        print(f"{RED}○ mic opening{OFF}", end="", flush=True)

    def close_mic(self) -> None:
        if self.stream:
            self.stream.abort()
            self.stream.close()
            self.stream = None

    def tail(self) -> np.ndarray:
        """Everything said so far, plus the end of the last word.

        The mic runs behind the voice (Bluetooth most), so audio is still arriving at key
        release. Keep going until 80 ms of quiet, 400 ms at most.
        """
        limit = time.perf_counter() + 0.4
        while True:
            audio = np.concatenate(self.frames) if self.frames else np.zeros(0, np.float32)
            n = len(audio) // 160
            if n:
                level = np.sqrt((audio[: n * 160].reshape(-1, 160) ** 2).mean(axis=1))
                if (level[-8:] < 0.1 * np.percentile(level, 95)).all():
                    break
            if time.perf_counter() > limit:
                break
            time.sleep(0.01)
        self.frames = []
        return audio

    def finish(self, released: float, used: frozenset[int]) -> None:
        audio = self.tail()
        t_stop = time.perf_counter()
        if len(audio) < RATE * 0.3:
            print(f"\r{DIM}too short, ignored{OFF}")
            return
        if not audio.any():
            print(f"\r{RED}mic is silent: allow the microphone for this terminal in "
                  f"System Settings > Privacy & Security, then restart it{OFF}")
            return
        text = transcribe(self.rec, audio)
        t_stt = time.perf_counter()
        if not text:
            print(f"\r{DIM}heard nothing{OFF}   ")
            return
        mode = "inbox" if len(used) == 2 else "send" if R_OPT in used else "paste"
        note = ""
        if mode == "inbox":
            agent, question = vox.route()
            if not agent:
                print(f"\r{YELLOW}no agent is running with the plugin; heard:{OFF} {text}")
                return
            vox.send(agent, text, question)
            note = f" -> {'answer to ' + question['name'] if question else agent[:8]}"
            done = time.perf_counter()
        else:
            done = paste(text, enter=mode == "send")
        ms = lambda a, b: round((b - a) * 1000, 1)  # noqa: E731
        row = {
            "day": time.strftime("%Y-%m-%d"), "mode": mode, "audio_s": round(len(audio) / RATE, 2),
            "words": len(text.split()), "mic_open_ms": round(self.mic_open_ms, 1),
            "stop_ms": ms(released, t_stop), "stt_ms": ms(t_stop, t_stt), "total_ms": ms(released, done),
        }
        with open(vox.HOME / "dictations.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
        color = GREEN if row["total_ms"] < 500 else YELLOW
        print(f"\r{color}{row['total_ms']:4.0f} ms{OFF} {mode}{note}: {text}")

    def show_questions(self) -> None:
        for q in vox.load(vox.QUESTIONS):
            if q["id"] not in self.seen_questions:
                self.seen_questions.add(q["id"])
                print(f"{YELLOW}? {q['name']} asks: {q['text']}{OFF}  (hold both right keys to answer)")
                subprocess.Popen(
                    ["osascript", "-e", "on run a", "-e",
                     'display notification (item 2 of a) with title (item 1 of a) sound name "Ping"',
                     "-e", "end run", f"{q['name']} asks (hold both right keys)", q["text"]],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def paste(text: str, enter: bool) -> float:
    """Paste at the cursor, then put the old clipboard back. Returns when the paste went out."""
    import AppKit
    import Quartz as Q

    def key(code: int, flags: int) -> None:
        for down in (True, False):
            e = Q.CGEventCreateKeyboardEvent(None, code, down)
            Q.CGEventSetFlags(e, flags)
            Q.CGEventPost(Q.kCGHIDEventTap, e)

    board = AppKit.NSPasteboard.generalPasteboard()
    saved = [[(t, i.dataForType_(t)) for t in i.types()] for i in board.pasteboardItems() or []]
    board.clearContents()
    board.setString_forType_(text, AppKit.NSPasteboardTypeString)
    mine = board.changeCount()
    key(9, Q.kCGEventFlagMaskCommand)  # Cmd+V
    if enter:
        time.sleep(0.06)  # let the terminal take the paste before Enter
        key(36, 0)
    done = time.perf_counter()

    def restore() -> None:
        if board.changeCount() != mine:
            return  # someone copied something since; leave it
        items = []
        for old in saved:
            item = AppKit.NSPasteboardItem.alloc().init()
            for t, data in old:
                if data is not None:
                    item.setData_forType_(data, t)
            items.append(item)
        board.clearContents()
        if items:
            board.writeObjects_(items)

    threading.Timer(0.4, restore).start()
    return done


def main() -> None:
    vox.HOME.mkdir(exist_ok=True)
    print("loading the speech model...")
    rec = load_model()
    if "bench" in sys.argv:
        return bench(rec)
    d = Daemon(rec)
    listen(d, d.work, __doc__.split("\n\n")[1])


def listen(d: Daemon, work, intro: str) -> None:
    """Check permissions, warm the mic, run `work` in a thread and the hotkeys here."""
    import ApplicationServices as AS
    import Quartz as Q

    if not Q.CGPreflightListenEventAccess():
        Q.CGRequestListenEventAccess()
    if not AS.AXIsProcessTrusted():
        AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True})
        print(f"{YELLOW}Allow this terminal under Privacy & Security > Accessibility, "
              f"then quit and reopen the terminal.{OFF}")
    d.tap = Q.CGEventTapCreate(
        Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly,
        Q.CGEventMaskBit(Q.kCGEventFlagsChanged) | Q.CGEventMaskBit(Q.kCGEventKeyDown),
        d.on_event, None)
    if not d.tap:
        sys.exit(f"{RED}no keyboard access: allow this terminal under Privacy & Security > "
                 f"Input Monitoring and Accessibility, then quit and reopen it{OFF}")
    src = Q.CFMachPortCreateRunLoopSource(None, d.tap, 0)
    Q.CFRunLoopAddSource(Q.CFRunLoopGetCurrent(), src, Q.kCFRunLoopDefaultMode)
    d.start(time.perf_counter())  # the first open takes seconds; spend them here
    d.close_mic()
    print(f"\rmic warmed up in {d.mic_open_ms:.0f} ms")
    print(intro)
    print(f"mic: {sd.query_devices(MIC, 'input')['name']}   Ctrl-C quits\n{GREEN}ready{OFF}")
    threading.Thread(target=work, daemon=True).start()
    try:
        while True:
            Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, 0.5, False)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
