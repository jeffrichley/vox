"""PROTOTYPE, throwaway. Speaks text with Pocket TTS's Rust program, and can be cut off at once."""

import hashlib
import http.client
import os
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import sounddevice as sd

CACHE = Path.home() / "Library/Caches/vox-prototype"
NAME = "pocket-tts-3.3.0-aarch64-apple-darwin"
URL = f"https://github.com/kyutai-labs/pocket-tts/releases/download/v4.0.1/{NAME}.tar.gz"
SHA256 = "ee9ca6c7c000ee72c5846e3a8ba01d08f56636d94a614d2259c3f12b8fd69afa"
PORT = int(os.environ.get("VOX_PROTO_PORT", "8137"))
RATE = 24000
# English voices whose licence allows a paid product. Left out: cosette and jean (non-commercial).
VOICES = ["alba", "anna", "azelma", "bill_boerst", "caro_davy", "charles", "eponine", "eve", "fantine",
          "george", "jane", "javert", "marius", "mary", "michael", "paul", "peter_yearsley",
          "stuart_bell", "vera"]


def program() -> str:
    exe = CACHE / NAME / "pocket-tts"
    if not exe.exists():
        print("downloading the voice program once (8 MB)...")
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp, _ = urllib.request.urlretrieve(URL)
        if hashlib.sha256(Path(tmp).read_bytes()).hexdigest() != SHA256:
            sys.exit("the voice program's checksum is wrong; not running it")
        with tarfile.open(tmp) as t:
            t.extractall(CACHE, filter="data")
        os.unlink(tmp)
    return str(exe)


def tone(hz: float, seconds: float = 0.09) -> np.ndarray:
    t = np.arange(int(RATE * seconds)) / RATE
    return (0.15 * np.sin(2 * np.pi * hz * t) * np.sin(np.pi * t / seconds)).astype(np.float32)


TALK_NOW = np.concatenate([np.zeros(int(RATE * 0.12), np.float32), tone(660), tone(990)])
GOT_IT = np.concatenate([tone(990), tone(660)])


class Voice:
    """voice: a stock name, a .wav to clone, or a saved .safetensors voice."""

    def __init__(self, voice: str = "anna", model: str = "english", keep: Path = CACHE) -> None:
        exe = program()
        if voice.lower().endswith((".wav", ".mp3", ".flac")):  # clone once, then reuse the saved voice
            src = Path(voice).expanduser()
            digest = hashlib.sha256(src.read_bytes()).hexdigest()[:8]
            saved = keep / "voices" / f"{src.stem}-{digest}-{model}.safetensors"
            if not saved.exists():
                print("cloning the voice once (downloads a 240 MB model the first time)...")
                saved.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([exe, "export-voice", "-q", "--language", model, str(src), str(saved)], check=True)
            voice = str(saved)
        self.proc = subprocess.Popen(
            [exe, "serve", "--port", str(PORT), "--language", model, "--default-voice", voice],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("loading the voice (downloads 220 MB the first time)...")
        while True:
            try:
                c = http.client.HTTPConnection("localhost", PORT, timeout=2)
                c.request("GET", "/health")
                if c.getresponse().status == 200:
                    break
            except OSError:
                if self.proc.poll() is not None:
                    sys.exit("the voice program stopped: is another prototype running?")
                time.sleep(0.2)
        self.stream: sd.OutputStream | None = None
        self.silent = "VOX_PROTO_SILENT" in os.environ  # for tests: real timing, no sound

    def play(self, text: str, then: np.ndarray | None = None, voice: str | None = None) -> None:
        """Start speaking and return. `then` is a sound that follows the last word."""
        self.close()
        self.buf: list[np.ndarray] = []
        self.fetched = self.stopped = False
        self.asked, self.first, self.played = time.perf_counter(), None, 0
        self.ended = threading.Event()
        token = self.ended  # a cut-off reply's thread must not feed the next one
        if text:
            threading.Thread(target=self._fetch, args=(text, then, voice, token), daemon=True).start()
        else:
            self.buf, self.fetched = [then], True
        self.stream = sd.OutputStream(samplerate=RATE, channels=1, dtype="float32",
                                      latency="low", callback=self._fill)
        self.stream.start()

    def _fetch(self, text, then, voice, token) -> None:
        form = {"text": text} | ({"voice_url": voice} if voice else {})
        try:
            c = http.client.HTTPConnection("localhost", PORT, timeout=30)
            c.request("POST", "/tts", urllib.parse.urlencode(form),
                      {"Content-Type": "application/x-www-form-urlencoded"})
            r = c.getresponse()
            if r.status != 200:
                raise OSError(r.read().decode())
            r.read(44)  # WAV header
            odd = b""
            while (data := r.read1(65536)) and not token.is_set():
                data = odd + data
                odd = data[len(data) & ~1:]
                pcm = np.frombuffer(data[:len(data) & ~1], np.int16).astype(np.float32) / 32768
                if token is self.ended:
                    self.buf.append(pcm)
            c.close()  # hanging up early stops the generation
        except OSError as e:
            print(f"voice failed: {e}")
        if token is self.ended:
            if then is not None:
                self.buf.append(then)
            self.fetched = True

    def _fill(self, out, frames, _time, _status) -> None:
        out.fill(0)
        n = 0
        while n < frames and self.buf and not self.stopped:
            chunk = self.buf[0]
            k = min(len(chunk), frames - n)
            if not self.silent:
                out[n:n + k, 0] = chunk[:k]
            if k == len(chunk):
                self.buf.pop(0)
            else:
                self.buf[0] = chunk[k:]
            n += k
        if n and self.first is None:
            self.first = time.perf_counter()
        self.played += n
        if n == 0 and (self.stopped or (self.fetched and not self.buf)):
            self.ended.set()

    @property
    def playing(self) -> bool:
        return self.stream is not None and not self.ended.is_set() and not self.stopped

    def cut(self) -> bool:
        """Silence at once. Safe from any thread; True if something was playing."""
        was = self.playing
        if was:
            self.stopped = True
        return was

    def close(self) -> None:
        if self.stream:
            self.stopped = True
            self.ended.set()
            self.stream.abort()
            self.stream.close()
            self.stream = None

    def quit(self) -> None:
        self.close()
        self.proc.terminate()
