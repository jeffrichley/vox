"""One ASR model per process. Written for this research; the Mini runner is a re-implementation of what
FluidVoice's transcribe.py documents (own code, not theirs: model-repo code is never executed).

usage:
  asr.py <model> transcribe <manifest.jsonl> <out.jsonl>     # model: base | pro | mini
  asr.py <model> bench <wav> <runs> [warmup]                 # prints JSON with per-run ms
  asr.py <model> load                                        # load only (for the load-test / peak memory)
env: VOX_BASE_DIR, VOX_PRO_DIR, VOX_MINI_DIR  model folders.   Threads: 6 for every model."""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

THREADS = 6
RATE = 16000
BASE = Path(os.environ.get("VOX_BASE_DIR", Path.home() / "Library/Caches/vox-prototype/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"))
PRO = Path(os.environ.get("VOX_PRO_DIR", "fluid-speech-pro-onnx"))
MINI = Path(os.environ.get("VOX_MINI_DIR", "fluid-speech-mini-onnx"))


class Sherpa:
    """Same call as prototypes/speak-loop/daemon.py load_model/transcribe (minus its filler regex)."""

    def __init__(self, enc, dec, joi, tokens):
        import sherpa_onnx

        self.rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(enc), decoder=str(dec), joiner=str(joi), tokens=str(tokens),
            model_type="nemo_transducer", num_threads=THREADS)
        self.transcribe(np.zeros(RATE, dtype=np.float32))

    def transcribe(self, audio):
        s = self.rec.create_stream()
        s.accept_waveform(RATE, audio)
        self.rec.decode_stream(s)
        return s.result.text


class Mini:
    """FluidVoice Mini ONNX: frontend.onnx (conv subsampling, chunked) -> encoder.onnx -> TDT greedy with
    decoder.onnx + joint.onnx. Features: pre-emphasis 0.97, n_fft 512, win 400, hop 160, 128 mel, per-clip normalisation."""

    def __init__(self, d):
        import onnxruntime as ort

        self.cfg = json.load(open(d / "config.json"))
        self.filters = np.load(d / "mel_filters.npy").astype(np.float32)
        t = json.load(open(d / "tokenizer.json", encoding="utf-8"))
        self.pieces = {i: s for s, i in t["model"]["vocab"].items()}
        self.skip = {self.cfg["blank_token_id"], self.cfg["pad_token_id"]}
        for a in t.get("added_tokens", []):
            self.pieces[a["id"]] = a["content"]
            if a.get("special"):
                self.skip.add(a["id"])
        so = ort.SessionOptions()
        so.intra_op_num_threads = THREADS
        so.enable_cpu_mem_arena = False
        so.enable_mem_pattern = False
        small = ort.SessionOptions()
        small.intra_op_num_threads = 1
        P = ["CPUExecutionProvider"]
        self.frontend = ort.InferenceSession(str(d / "frontend.onnx"), so, providers=P)
        self.encoder = ort.InferenceSession(str(d / "encoder.onnx"), so, providers=P)
        self.decoder = ort.InferenceSession(str(d / "decoder.onnx"), small, providers=P)
        self.joint = ort.InferenceSession(str(d / "joint.onnx"), small, providers=P)
        self.transcribe(np.zeros(RATE, dtype=np.float32))

    def log_mel(self, x):
        c = self.cfg
        n_fft, hop, win = c["n_fft"], c["hop_length"], c["win_length"]
        x = np.concatenate([x[:1], x[1:] - np.float32(c["preemphasis"]) * x[:-1]])
        w = np.zeros(n_fft)
        n = np.arange(win)
        w[(n_fft - win) // 2:(n_fft - win) // 2 + win] = 0.5 - 0.5 * np.cos(2 * np.pi * n / (win - 1))
        pad = np.pad(x, n_fft // 2)
        frames = 1 + len(x) // hop
        mel = np.empty((frames, self.filters.shape[0]), np.float32)
        for a in range(0, frames, 256):
            idx = np.arange(n_fft)[None] + hop * np.arange(a, min(a + 256, frames))[:, None]
            sp = np.fft.rfft(pad[idx].astype(np.float64) * w, axis=1)
            mel[a:a + len(idx)] = np.log((sp.real ** 2 + sp.imag ** 2).astype(np.float32) @ self.filters.T + np.float32(2.0 ** -24))
        valid = min(len(x) // hop, frames)
        m = mel[:valid].mean(0)
        sd = np.sqrt(((mel[:valid] - m) ** 2).sum(0) / max(valid - 1, 1))
        out = (mel - m) / (sd + 1e-5)
        out[valid:] = 0
        return out[None].astype(np.float32), (np.arange(frames) < valid).astype(np.int64)[None]

    def sub(self, f):
        c = self.cfg
        pad = (c["subsampling_kernel"] - 1) // 2 * 2 - c["subsampling_kernel"]
        for _ in range(c["subsampling_layers"]):
            f = int(np.floor((f + pad) / c["subsampling_stride"] + 1.0))
        return f

    def encode(self, feats, mask):
        c = self.cfg
        factor = c["subsampling_stride"] ** c["subsampling_layers"]
        frames, total, step = feats.shape[1], self.sub(feats.shape[1]), c["frontend_chunk_frames"]
        parts = []
        for a in range(0, total, step):
            b = min(a + step, total)
            s = factor * (a - 1) if a else 0
            e = min(frames, factor * (b + 1))
            y = self.frontend.run(None, {"input_features": feats[:, s:e], "attention_mask": mask[:, s:e]})[0]
            parts.append(y[:, (1 if a else 0):(1 if a else 0) + b - a])
        hidden = np.concatenate(parts, 1)
        valid = self.sub(int(mask.sum()))
        return self.encoder.run(None, {"hidden_states": hidden, "length": np.array([valid], np.int64)})[0][0], valid

    def greedy(self, enc, valid):
        c = self.cfg
        V, blank, eos, dur = c["vocab_size"], c["blank_token_id"], c.get("eos_token_id"), c["durations"]
        st = np.zeros((c["decoder_layers"], 1, c["decoder_hidden_size"]), np.float32)
        d, h, cc = self.decoder.run(None, {"token": np.array([[blank]], np.int64), "h_in": st, "c_in": st})
        T = enc.shape[0]
        budget = c["max_symbols_per_step"] * T - 1
        toks, t = [], 0
        while True:
            lg = self.joint.run(None, {"encoder_frame": enc[min(t, T - 1)][None], "decoder_out": d})[0][0]
            tok = int(lg[:V].argmax())
            step = dur[int(lg[V:].argmax())]
            if tok == blank and step == 0:
                step = 1
            toks.append(tok)
            t += step
            if t >= valid or len(toks) >= budget or tok == eos:
                return toks
            if tok != blank:
                d, h, cc = self.decoder.run(None, {"token": np.array([[tok]], np.int64), "h_in": h, "c_in": cc})

    def one(self, wav):
        feats, mask = self.log_mel(wav)
        enc, valid = self.encode(feats, mask)
        text = "".join(self.pieces.get(i, "") for i in self.greedy(enc, valid) if i not in self.skip).replace("▁", " ")
        return text.strip()

    def transcribe(self, audio):
        # clips here are <= 40 s (config max_single_pass_seconds), so no splitting is needed
        assert len(audio) <= self.cfg["max_single_pass_seconds"] * RATE
        return self.one(audio) if len(audio) >= 320 else ""


def build(name):
    if name == "base":
        return Sherpa(BASE / "encoder.int8.onnx", BASE / "decoder.int8.onnx", BASE / "joiner.int8.onnx", BASE / "tokens.txt")
    if name == "pro":
        return Sherpa(PRO / "encoder-model.int8.onnx", PRO / "decoder.int8.onnx", PRO / "joiner.int8.onnx", PRO / "vocab.txt")
    if name == "mini":
        return Mini(MINI)
    raise SystemExit("model: base|pro|mini")


def load(path):
    a, sr = sf.read(path, dtype="float32")
    assert sr == RATE and a.ndim == 1, path
    return a


if __name__ == "__main__":
    name, mode = sys.argv[1], sys.argv[2]
    t0 = time.perf_counter()
    m = build(name)
    load_s = time.perf_counter() - t0
    if mode == "load":
        print(json.dumps({"model": name, "load_s": round(load_s, 2)}))
    elif mode == "transcribe":
        rows = [json.loads(line) for line in open(sys.argv[3])]
        t = time.perf_counter()
        with open(sys.argv[4], "w") as out:
            for r in rows:
                out.write(json.dumps({"id": r["id"], "hyp": m.transcribe(load(r["audio"]))}) + "\n")
        print(json.dumps({"model": name, "clips": len(rows), "load_s": round(load_s, 2), "wall_s": round(time.perf_counter() - t, 1)}))
    elif mode == "bench":
        audio = load(sys.argv[3])
        runs, warm = int(sys.argv[4]), int(sys.argv[5]) if len(sys.argv) > 5 else 3
        for _ in range(warm):
            m.transcribe(audio)
        ms = []
        for _ in range(runs):
            t = time.perf_counter()
            text = m.transcribe(audio)
            ms.append((time.perf_counter() - t) * 1000)
        print(json.dumps({"model": name, "audio_s": round(len(audio) / RATE, 2), "runs": runs, "median_ms": round(float(np.median(ms)), 1),
                          "max_ms": round(max(ms), 1), "min_ms": round(min(ms), 1), "ms": [round(x, 1) for x in ms], "text": text[:80]}))
