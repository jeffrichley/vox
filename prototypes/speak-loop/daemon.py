#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["numpy", "sherpa-onnx", "sounddevice", "pyobjc-framework-Quartz", "pyobjc-framework-Cocoa", "pyobjc-framework-ApplicationServices"]
# ///
"""PROTOTYPE, throwaway. Question: with several agents, who gets what you say, and who speaks?

Hold a key, talk, let go:
  right Command                 paste at the cursor
  right Option                  paste, then Enter
  right Command + right Option  to an agent. The label on screen says which one, before you talk.
                                Wrong one? Press its number while holding, or start with its name: "Travel, ..."
Pressing any other key while holding cancels the Dictation. Pressing a key while vox speaks cuts it off.

Claude's Questions and updates are spoken. After a Question the mic opens by itself:
answer, then stop talking. Options:
  --voice NAME|FILE   a stock voice, a .wav to clone, or a saved .safetensors voice
  --no-open-mic       don't open the mic after a Question
  --pause SECONDS     how long a silence ends your answer (default 1.5)
  --mic NAME          pick a mic by part of its name
  --save-audio        keep recordings of open-mic answers, to find out why one was misheard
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
sys.path.insert(0, str(Path(__file__).parent))
import routing  # noqa: E402
from hud import Hud  # noqa: E402
from voice import GOT_IT, TALK_NOW, Voice  # noqa: E402

vox = SourceFileLoader("voxcli", str(Path(__file__).parent / "plugin/bin/vox")).load_module()

CACHE = Path.home() / "Library/Caches/vox-prototype"
MODEL = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL}.tar.bz2"
RATE = 16000
# --mic NAME picks a mic by part of its name; otherwise the Mac's default
MIC = sys.argv[sys.argv.index("--mic") + 1] if "--mic" in sys.argv else None
VAD_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"


def option(name: str, default: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


PAUSE = float(option("--pause", "1.5"))  # this much silence ends a spoken answer
NO_ANSWER = 10.0  # nobody speaks: close the mic, the Question stays
R_CMD, R_OPT = 54, 61  # macOS key codes
NUMBERS = {18: 1, 19: 2, 20: 3, 21: 4, 23: 5, 22: 6, 26: 7, 28: 8, 25: 9}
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


def load_vad() -> sherpa_onnx.VoiceActivityDetector:
    f = CACHE / "silero_vad.onnx"
    if not f.exists():
        tmp, _ = urllib.request.urlretrieve(VAD_URL)
        Path(tmp).rename(f)
    c = sherpa_onnx.VadModelConfig()
    c.silero_vad.model = str(f)
    c.silero_vad.min_silence_duration = 0.1
    c.silero_vad.min_speech_duration = 0.1
    c.sample_rate = RATE
    return sherpa_onnx.VoiceActivityDetector(c, buffer_size_in_seconds=120)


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


def is_bluetooth() -> bool:
    name = sd.query_devices(MIC, "input")["name"]
    out = subprocess.run(["system_profiler", "SPAudioDataType", "-json"], capture_output=True, text=True)
    devices = [d for g in json.loads(out.stdout)["SPAudioDataType"] for d in g.get("_items", [])]
    return any(d["_name"] == name and "bluetooth" in d.get("coreaudio_device_transport", "") for d in devices)


class FakeMic:
    def __init__(self, on_audio) -> None:
        import wave

        with wave.open(os.environ["VOX_PROTO_MIC_WAV"]) as w:
            self.audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        self.on, self.on_audio = True, on_audio
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        t, i = time.perf_counter(), 0
        while self.on:
            part = self.audio[i:i + 160]
            self.on_audio(np.pad(part, (0, 160 - len(part)))[:, None])
            i += 160
            time.sleep(max(0, t + i / RATE - time.perf_counter()))

    def abort(self) -> None:
        self.on = False

    close = abort


class Daemon:
    def __init__(self, rec: sherpa_onnx.OfflineRecognizer, voice: Voice | None = None) -> None:
        self.rec = rec
        self.voice = voice
        self.vad = load_vad() if voice else None
        self.speaking: dict | None = None  # the reply being spoken
        self.asked: dict | None = None  # the Question spoken last; the next answer is for it
        self.listening: dict | None = None  # the open mic's state
        self.events: queue.Queue = queue.Queue()
        self.held: set[int] = set()
        self.used: set[int] = set()  # every hotkey touched during this Dictation
        self.frames: list[np.ndarray] = []
        self.stream: sd.InputStream | None = None
        self.seen_questions: set[str] = set()
        self.spoken: set[str] = set()
        self.bluetooth = is_bluetooth()
        self.hud = Hud()
        self.spoke: tuple[str, str, float] | None = None  # who spoke last, what kind, when it ended
        self.last: str | None = None  # the agent talked to last
        self.ctx: dict = {}  # what the routing rules knew when the keys went down
        self.unsent: dict | None = None  # words nobody was chosen for yet
        self.picking = False  # number keys belong to vox now

    # --- hotkey (main thread; must return fast, so it only queues) ---
    def on_event(self, _proxy, kind, event, _info):
        import Quartz as Q

        if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
            Q.CGEventTapEnable(self.tap, True)
            return event
        code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
        now = time.perf_counter()
        if kind == Q.kCGEventKeyDown:
            if code in NUMBERS and (len(self.used) == 2 if self.held else self.picking):
                self.events.put(("number", now, NUMBERS[code]))
                return None  # the app in front must not get it
            if self.held:
                self.held.clear()
                self.events.put(("cancel", now, None))
            return event
        if code not in BITS:
            return event
        if Q.CGEventGetFlags(event) & BITS[code]:
            if not self.held:
                if self.voice:
                    self.voice.cut()  # silence first, everything else after
                self.used = set()
                self.events.put(("start", now, None))
            self.held.add(code)
            self.used.add(code)
            if len(self.used) == 2:
                self.events.put(("both", now, None))
        elif code in self.held:
            self.held.discard(code)
            if not self.held:
                self.events.put(("stop", now, frozenset(self.used)))
        return event

    # --- worker thread ---
    def work(self) -> None:
        while True:
            try:
                kind, at, used = self.events.get(timeout=0.03)
            except queue.Empty:
                try:
                    self.tick()
                except Exception as e:
                    self.close_mic()
                    self.speaking = self.listening = None
                    self.hud.hide()
                    print(f"{RED}{type(e).__name__}: {e}{OFF}")
                continue
            try:
                if kind == "start":
                    if self.listening:  # a key wins over the open mic; the Question stays
                        self.listening = None
                        self.close_mic()
                        print(f"\r{DIM}open mic closed: key pressed{OFF}")
                    self.drop_unsent()
                    self.look(cut=self.speaking)
                    self.start(at)
                    self.end_reply(cut=bool(self.voice and self.voice.stopped))
                elif kind == "both":
                    self.show_target()
                elif kind == "number":
                    self.pick(used)
                elif kind == "cancel":
                    self.close_mic()
                    self.hud.hide()
                    print(f"\r{DIM}cancelled{OFF}          ")
                elif self.stream:
                    self.finish(at, used)
                    self.close_mic()  # ~120 ms, so after the paste, not before
            except Exception as e:  # a prototype keeps running and says what broke
                self.close_mic()
                print(f"{RED}{type(e).__name__}: {e}{OFF}")

    # --- who gets it ---
    def look(self, cut: dict | None = None) -> None:
        """Note what the rules need at the moment the keys go down: focus may move while talking."""
        t = time.perf_counter()
        spoke = None
        if cut:
            spoke = (cut["agent"], cut["kind"], 0.0)
        elif self.spoke:
            spoke = (*self.spoke[:2], time.perf_counter() - self.spoke[2])
        agents = vox.running()
        self.ctx = {"agents": agents, "spoke": spoke, "focused": focused_agent(agents), "last": self.last, "picked": None}
        self.ctx["look_ms"] = round((time.perf_counter() - t) * 1000, 1)

    def target(self, named: list[dict] = ()) -> routing.Target:
        c = self.ctx
        return routing.choose(c["agents"], vox.load(vox.QUESTIONS), picked=c["picked"], named=named, spoke=c["spoke"],
                              focused=c["focused"], last=c["last"], settings=vox.settings())

    def show_target(self) -> None:
        t, agents = self.target(), self.ctx["agents"]
        if not agents:
            return self.hud.show("no agent is running with the vox plugin", seconds=3)
        numbered = "   ".join(f"{i} {a['name']}" for i, a in enumerate(agents[:9], 1)) if len(agents) > 1 else ""
        if not t.agent:
            return self.hud.show("→ who? say a name or press a number", numbered)
        q = routing.question_for(t.agent, vox.load(vox.QUESTIONS), self.asked and self.asked["id"])
        self.hud.show(f"→ {t.agent['name']}  ({t.why})", "\n".join(x for x in (q and f"answers: {q['text']}", numbered) if x))

    def pick(self, n: int) -> None:
        agents = self.unsent["choices"] if self.unsent else self.ctx.get("agents", [])
        if n > len(agents):
            return
        if self.unsent:
            u, self.unsent, self.picking = self.unsent, None, False
            self.deliver(agents[n - 1], u["text"], "picked after")
        elif self.ctx:
            self.ctx["picked"] = agents[n - 1]["id"]
            self.show_target()

    def drop_unsent(self) -> None:
        if self.unsent:
            print(f"\r{YELLOW}not sent to anyone:{OFF} {self.unsent['text']}")
        self.unsent, self.picking = None, False

    def deliver(self, agent: dict, text: str, why: str) -> dict | None:
        q = routing.question_for(agent, vox.load(vox.QUESTIONS), self.asked and self.asked["id"])
        vox.send(agent["id"], text, q, away=self.ctx.get("focused") != agent["id"])
        self.last = agent["id"]
        self.hud.show(f"→ {agent['name']}" + ("  (answer)" if q else ""), text, seconds=2.5)
        print(f"\r{GREEN}→ {agent['name']}{OFF} {DIM}[{why}{', answer' if q else ''}]{OFF} {text}")
        with open(vox.HOME / "routes.jsonl", "a") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "to": agent["name"], "why": why, "answer": bool(q),
                                "agents": len(self.ctx.get("agents", [])), "look_ms": self.ctx.get("look_ms"), "text": text}) + "\n")
        return q

    def start(self, at: float) -> None:
        try:
            self.open_mic(at)
        except sd.PortAudioError:  # the mic changed or the Mac slept: look again, once
            self.stream = None
            sd._terminate()
            sd._initialize()
            self.open_mic(at)
            self.bluetooth = is_bluetooth()

    def open_mic(self, at: float) -> None:
        self.frames = []
        hearing = False

        def on_audio(data: np.ndarray, *_: object) -> None:
            nonlocal hearing
            self.frames.append(data[:, 0].copy())
            if not hearing and data.any():  # a Bluetooth mic sends pure zeros at first
                hearing = True
                print(f"\r{GREEN}● talk now{OFF}   ", end="", flush=True)

        if "VOX_PROTO_MIC_WAV" in os.environ:  # for tests: a recording instead of the mic
            self.stream = FakeMic(on_audio)
            self.mic_open_ms = 0.0
            return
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
        """Everything said so far. A Bluetooth mic runs behind, so wait for the last word."""
        if self.bluetooth:
            time.sleep(0.2)
        frames, self.frames = self.frames, []
        return np.concatenate(frames) if frames else np.zeros(0, np.float32)

    # --- speaking ---
    def tick(self) -> None:
        if self.listening:
            return self.listen_for_answer()
        self.show_questions()
        if self.unsent:
            if time.perf_counter() - self.unsent["at"] > 10:
                self.drop_unsent()
                self.hud.show("not sent", seconds=2)
            return
        if not self.voice or self.stream:  # the person is dictating: the reply waits
            return
        if self.speaking:
            if not self.voice.playing:
                self.end_reply(cut=self.voice.stopped)
            return
        updates = vox.load(vox.SPEECH)
        questions = [q for q in vox.load(vox.QUESTIONS) if q["id"] not in self.spoken]
        if not updates and not questions:
            return
        agents = vox.running()
        kind, m = routing.next_to_speak(updates, questions, focused_agent(agents))
        if kind == "update":
            Path(m["_path"]).unlink(missing_ok=True)
        else:
            self.spoken.add(m["id"])
        agent = next((a for a in agents if a["id"] == m["agent"]), None)
        if agent and not vox.MUTED.exists():  # a closed session has nothing more to say
            self.speak(m | {"kind": kind, "name": agent["name"], "voice": agent["voice"], "several": len(agents) > 1})

    def speak(self, m: dict) -> None:
        self.speaking = m
        if m["kind"] == "question":
            self.asked = m
        opens = m["kind"] == "question" and "--no-open-mic" not in sys.argv
        print(f"{YELLOW}♪ {m['name']}:{OFF} {m['text']}")
        self.hud.show(f"♪ {m['name']}", m["text"])
        who = vox.settings()["who"]
        words = m["text"]
        if m["several"] and who in ("name", "both"):
            words = f"{m['name']} {'asks' if opens or m['kind'] == 'question' else 'here'}: {words}"
        self.voice.play(words, then=TALK_NOW if opens else None,
                        voice=m["voice"] if m["several"] and who in ("voice", "both") else None)

    def end_reply(self, cut: bool) -> None:
        m, self.speaking = self.speaking, None
        if not m:
            return
        self.spoke = (m["agent"], m["kind"], time.perf_counter())
        if not cut:
            self.hud.hide()
        v = self.voice
        v.close()
        first = v.first and round((v.first - v.asked) * 1000)
        with open(vox.HOME / "replies.jsonl", "a") as f:
            f.write(json.dumps({
                "at": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": m["kind"], "name": m["name"], "text": m["text"],
                "first_sound_ms": first, "waited_ms": round((time.time() - m["time"]) * 1000 - (time.perf_counter() - v.asked) * 1000),
                "played_s": round(v.played / 24000, 1), "cut": cut}) + "\n")
        print(f"{DIM}  {'cut off' if cut else 'spoken'} after {v.played / 24000:.1f} s, first sound {first} ms{OFF}")
        if m["kind"] == "question" and not cut and not self.stream and "--no-open-mic" not in sys.argv:
            self.look()
            self.start(time.perf_counter())
            self.hud.show(f"🎙 {m['name']} is listening", m["text"])
            self.vad.reset()
            self.listening = {"q": m, "fed": 0, "since": time.perf_counter(), "last": None}

    def listen_for_answer(self) -> None:
        s, now = self.listening, time.perf_counter()
        audio = np.concatenate(self.frames) if self.frames else np.zeros(0, np.float32)
        while len(audio) - s["fed"] >= 512:
            self.vad.accept_waveform(audio[s["fed"]:s["fed"] + 512])
            s["fed"] += 512
            while not self.vad.empty():
                self.vad.pop()
            if self.vad.is_speech_detected():
                s["last"] = now
                s["from"] = s.get("from", s["fed"])
                s["to"] = s["fed"]
        pending = Path(s["q"]["_path"]).exists()
        if pending and (now - s["last"] < PAUSE if s["last"] else now - s["since"] < NO_ANSWER):
            return
        self.listening = None
        if not pending or not s["last"]:
            self.close_mic()
            self.hud.hide()
            self.spoke = (s["q"]["agent"], "question", now)
            self.voice.play("", then=GOT_IT)
            print(f"\r{DIM}mic closed, {'nobody answered; hold both right keys to answer later' if pending else 'the Question is gone'}{OFF}")
            return
        if "--save-audio" in sys.argv:
            import wave

            (vox.HOME / "answers").mkdir(exist_ok=True)
            with wave.open(str(vox.HOME / "answers" / f"{time.strftime('%H%M%S')}.wav"), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(RATE)
                w.writeframes((audio * 32767).astype(np.int16).tobytes())
        # only the part with speech: long quiet before and after invites made-up words
        self.frames = [audio[max(0, s["from"] - RATE // 2):s["to"] + RATE // 4]]
        self.finish(now, frozenset((R_CMD, R_OPT)), hands_free=True)
        self.close_mic()
        self.voice.play("", then=GOT_IT)

    def finish(self, released: float, used: frozenset[int], hands_free: bool = False) -> None:
        audio = self.tail()
        self.hud.hide()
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
            if not self.ctx["agents"]:
                print(f"\r{YELLOW}no agent is running with the plugin; heard:{OFF} {text}")
                return
            if hands_free:  # an answer is for the agent that asked, whatever is on screen
                asker = next((a for a in self.ctx["agents"] if a["id"] == self.asked["agent"]), None)
                t, rest = routing.Target(asker, "answered"), text
            else:
                named, rest = routing.called(text, self.ctx["agents"])
                t = self.target(named)
            if t.agent:
                self.deliver(t.agent, rest, t.why)
                note = f" -> {t.agent['name']}"
            else:
                choices = t.choices[:9]
                self.unsent = {"text": rest, "choices": choices, "at": time.perf_counter()}
                self.picking = True
                self.hud.show("who gets this? press a number", "   ".join(f"{i} {a['name']}" for i, a in enumerate(choices, 1)) + f"\n{rest}")
                note = " -> waiting for a number"
            done = time.perf_counter()
        else:
            done = paste(text, enter=mode == "send")
        ms = lambda a, b: round((b - a) * 1000, 1)  # noqa: E731
        row = {
            "day": time.strftime("%Y-%m-%d"), "mode": "open-mic" if hands_free else mode, "audio_s": round(len(audio) / RATE, 2),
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
                if "VOX_PROTO_SILENT" in os.environ:  # tests must not pop up on the person's screen
                    continue
                subprocess.Popen(
                    ["osascript", "-e", "on run a", "-e",
                     'display notification (item 2 of a) with title (item 1 of a) sound name "Ping"',
                     "-e", "end run", f"{q['name']} asks (hold both right keys)", q["text"]],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def focused_agent(agents: list[dict]) -> str | None:
    """The agent in the focused herdr pane. Other terminals aren't supported in this prototype."""
    import AppKit

    if "VOX_PROTO_FOCUS" in os.environ:  # for tests: a terminal id
        pane = os.environ["VOX_PROTO_FOCUS"]
    else:
        app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if not app or app.bundleIdentifier() != "dev.herdr.app":
            return None
        try:
            out = subprocess.run(["herdr-app", "status"], capture_output=True, text=True, timeout=0.3).stdout
            pane = json.loads(out).get("agent")
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    return next((a["id"] for a in agents if pane and a.get("terminal") == pane), None)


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
    others = subprocess.run(["pgrep", "-f", r"^[^ ]*python[^ ]* [^ ]*daemon\.py"], capture_output=True, text=True).stdout.split()
    if any(int(p) != os.getpid() for p in others):
        sys.exit(f"{RED}another vox daemon is running and would hear the same keys: quit it first{OFF}")
    print("loading the speech model...")
    rec = load_model()
    if "bench" in sys.argv:
        return bench(rec)
    d = Daemon(rec, Voice(option("--voice", "anna"), option("--model", "english"), Path.home() / ".vox-prototype-wipe-me"))
    d.voice.play("", then=GOT_IT)
    try:
        listen(d, d.work, __doc__.split("\n\n")[1])
    finally:
        d.voice.quit()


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
        Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionDefault,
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
            Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, 0.03, False)
            d.hud.draw()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
