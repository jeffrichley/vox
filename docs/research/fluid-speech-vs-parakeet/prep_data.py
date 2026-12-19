"""Decode downloaded parquet/tar data into 16 kHz mono WAVs + fixed manifests (random.Random(0), seeded sample).
usage: prep_data.py <downloads dir> <out dir>"""
import io
import json
import random
import sys
import tarfile
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import soundfile as sf
import soxr

src, out = Path(sys.argv[1]), Path(sys.argv[2])
N = {"librispeech-clean": 300, "ami-ihm": 300, "fleurs-en": 250}


def save(wav, sr, path):
    if wav.ndim > 1:
        wav = wav.mean(axis=1)
    if sr != 16000:
        wav = soxr.resample(wav, sr, 16000)
    sf.write(path, wav.astype(np.float32), 16000, subtype="PCM_16")
    return len(wav) / 16000


def pick(cands, n):
    cands = sorted(cands, key=lambda c: c["id"])
    return random.Random(0).sample(cands, min(n, len(cands)))


def parquet_set(name, path, idcol, textcol, filt):
    d = out / name
    d.mkdir(parents=True, exist_ok=True)
    t = pq.read_table(path)
    rows = t.to_pylist()
    cands = []
    for r in rows:
        cands.append({"id": str(r[idcol]), "text": r[textcol], "audio": r["audio"]["bytes"]})
    # decode lazily only for the picked clips; filter on text first, then on duration
    cands = [c for c in cands if len(c["text"].split()) >= 3]
    chosen = pick(cands, N[name] * 2)  # oversample, then keep the first N that pass the duration filter
    man = []
    for c in chosen:
        wav, sr = sf.read(io.BytesIO(c["audio"]), dtype="float32", always_2d=False)
        dur = len(wav) / sr
        if not filt(dur):
            continue
        p = d / f"{c['id']}.wav"
        save(wav, sr, p)
        man.append({"id": f"{name}/{c['id']}", "audio": str(p), "ref": c["text"], "set": name, "dur": round(dur, 2)})
        if len(man) == N[name]:
            break
    return man


man = []
man += parquet_set("librispeech-clean", src / "data_libri/test.clean.parquet", "id", "text", lambda d: 1.0 <= d <= 30)
man += parquet_set("ami-ihm", src / "data_ami/test0.parquet", "audio_id", "text", lambda d: 1.5 <= d <= 30)

# FLEURS en_us test: raw (cased, punctuated) transcript is column 3 of the tsv
d = out / "fleurs-en"
d.mkdir(parents=True, exist_ok=True)
refs = {}
for line in open(src / "data_fleurs/test.tsv", encoding="utf-8"):
    f = line.rstrip("\n").split("\t")
    refs[f[1]] = f[2]
cands = []
with tarfile.open(src / "data_fleurs/test.tar.gz") as tf:
    for m in tf.getmembers():
        n = Path(m.name).name
        if n in refs and m.isfile():
            cands.append({"id": n[:-4], "name": n, "member": m})
    chosen = pick(cands, N["fleurs-en"])
    for c in chosen:
        wav, sr = sf.read(io.BytesIO(tf.extractfile(c["member"]).read()), dtype="float32")
        p = d / f"{c['id']}.wav"
        dur = save(wav, sr, p)
        man.append({"id": f"fleurs-en/{c['id']}", "audio": str(p), "ref": refs[c["name"]], "set": "fleurs-en", "dur": round(dur, 2)})

with open(out / "manifest.jsonl", "w") as fh:
    for r in man:
        fh.write(json.dumps(r) + "\n")
from collections import Counter

print(Counter(r["set"] for r in man), "total hours", round(sum(r["dur"] for r in man) / 3600, 2))
