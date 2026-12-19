"""Pool speed rounds, size on disk, paired dev-term comparison, example differences. usage: summary.py <work dir>"""
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

w = Path(sys.argv[1])
o = w / "out"
print("== speed (pooled over rounds; per-round medians in brackets)")
cell = defaultdict(list)
for r in "ABC":
    for line in open(o / f"bench_{r}.jsonl"):
        j = json.loads(line)
        cell[(j["model"], round(j["audio_s"]))].append((r, j))
for (m, a), rows in sorted(cell.items(), key=lambda kv: (kv[0][1], kv[0][0])):
    allms = [x for _, j in rows for x in j["ms"]]
    print(f"{a:>3}s {m:5} n={len(allms)} median {st.median(allms):7.1f} max {max(allms):7.1f}  rounds " +
          " ".join(f"{r}:{j['median_ms']:.0f}/{j['max_ms']:.0f}" for r, j in rows))

print("== size on disk (weights actually loaded)")
home = Path.home() / "Library/Caches/vox-prototype/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
sets = {"base": [home / f for f in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")],
        "pro": [w / "dl_pro" / f for f in ("encoder-model.int8.onnx", "encoder-model.int8.onnx.data", "decoder.int8.onnx", "decoder.int8.onnx.data",
                                           "joiner.int8.onnx", "joiner.int8.onnx.data", "vocab.txt")],
        "mini": [w / "dl_mini" / f for f in ("frontend.onnx", "encoder.onnx", "encoder.onnx.data", "decoder.onnx", "joint.onnx", "mel_filters.npy", "tokenizer.json", "config.json")]}
for m, fs in sets.items():
    print(m, round(sum(f.stat().st_size for f in fs) / 1e6, 1), "MB", {f.name: round(f.stat().st_size / 1e6, 1) for f in fs if f.stat().st_size > 5e6})

print("== dev terms: paired, per (sentence, voice, term) hit/miss, vs base")
sys.path.insert(0, str(w))
from whisper_normalizer.english import EnglishTextNormalizer

norm = EnglishTextNormalizer()
dev = json.load(open(w / "say_dev/manifest.json"))
H = {m: {json.loads(l)["id"]: json.loads(l)["hyp"] for l in open(o / f"{m}.dev.jsonl")} for m in ("base", "pro", "mini")}


def hit(h, t):
    h = " " + norm(h) + " "
    for a in t.split("|"):
        a = norm(a)
        if " " + a + " " in h or " " + a.replace(" ", "") + " " in h:
            return True
    return False


for m in ("pro", "mini"):
    better = worse = 0
    gain, lose = Counter(), Counter()
    for r in dev:
        for t in r["terms"]:
            b, x = hit(H["base"][r["id"]], t), hit(H[m][r["id"]], t)
            if x and not b:
                better += 1
                gain[t.split("|")[0]] += 1
            if b and not x:
                worse += 1
                lose[t.split("|")[0]] += 1
    print(f"{m}: gains {better} {dict(gain)}  losses {worse} {dict(lose)}")

print("== daemon/pop-up as heard (all 5 voices, sentences containing them)")
for m in ("base", "pro", "mini"):
    heard = Counter()
    for r in dev:
        for t in r["terms"]:
            if t in ("daemon", "pop up|popup"):
                h = norm(H[m][r["id"]]).split()
                key = t.split("|")[0]
                heard[(key, "ok" if hit(H[m][r["id"]], t) else "miss")] += 1
    print(m, dict(heard))
