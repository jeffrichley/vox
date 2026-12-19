"""WER per set (Whisper EnglishTextNormalizer on reference and hypothesis for every model), paired bootstrap
vs the baseline, and developer-term hits.
usage: score.py <human manifest.jsonl> <dev manifest.json> <outdir with <model>.human.jsonl / <model>.dev.jsonl>"""
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

import jiwer
from whisper_normalizer.english import EnglishTextNormalizer

norm = EnglishTextNormalizer()
MODELS = ["base", "pro", "mini"]
out = Path(sys.argv[3])


def hyps(model, kind):
    p = out / f"{model}.{kind}.jsonl"
    return {json.loads(line)["id"]: json.loads(line)["hyp"] for line in open(p)}


def errs(ref, hyp):
    r, h = norm(ref).split(), norm(hyp).split()
    if not r:
        return None
    o = jiwer.process_words(" ".join(r), " ".join(h) if h else "")
    return o.substitutions + o.deletions + o.insertions, len(r)


def wer(pairs):
    e = sum(p[0] for p in pairs)
    n = sum(p[1] for p in pairs)
    return 100 * e / n


def boot_diff(a, b, n=2000):
    """95% CI of WER(b) - WER(a) over clips, paired bootstrap."""
    rnd = random.Random(1)
    idx = range(len(a))
    d = []
    for _ in range(n):
        s = [rnd.choice(idx) for _ in idx]
        d.append(wer([b[i] for i in s]) - wer([a[i] for i in s]))
    d.sort()
    return d[int(0.025 * n)], d[int(0.975 * n)]


human = [json.loads(line) for line in open(sys.argv[1])]
dev = json.load(open(sys.argv[2]))
res = {"human": {}, "dev": {}}
H = {m: hyps(m, "human") for m in MODELS}
sets = defaultdict(list)
for r in human:
    sets[r["set"]].append(r)
sets["ALL human"] = human
lines = []
for s, rows in sets.items():
    per = {m: [errs(r["ref"], H[m][r["id"]]) for r in rows] for m in MODELS}
    res["human"][s] = {"clips": len(rows), "words": sum(p[1] for p in per["base"] if p)}
    for m in MODELS:
        pp = [p for p in per[m] if p]
        res["human"][s][m] = round(wer(pp), 2)
    keep = [i for i, p in enumerate(per["base"]) if p]
    for m in ("pro", "mini"):
        lo, hi = boot_diff([per["base"][i] for i in keep], [per[m][i] for i in keep])
        res["human"][s][f"{m}_minus_base_ci95"] = [round(lo, 2), round(hi, 2)]

# developer vocabulary (synthetic, say voices)
D = {m: hyps(m, "dev") for m in MODELS}
voices = sorted({r["voice"] for r in dev})
for m in MODELS:
    hit = tot = 0
    byv = defaultdict(lambda: [0, 0])
    byterm = defaultdict(lambda: [0, 0])
    sent_full = 0
    pairs = []
    for r in dev:
        h = " " + norm(D[m][r["id"]]) + " "
        hc = " " + h.replace(" ", "") + " "  # joined, to catch 'pop up' vs 'popup'
        ok_all = True
        for t in r["terms"]:
            alts = [norm(a) for a in t.split("|")]
            ok = any((" " + a + " ") in h or a.replace(" ", "") in h.replace(" ", "") and len(a.replace(" ", "")) >= 4 and (" " + a.replace(" ", "") + " ") in h for a in alts)
            hit += ok
            tot += 1
            byv[r["voice"]][0] += ok
            byv[r["voice"]][1] += 1
            byterm[t.split("|")[0]][0] += ok
            byterm[t.split("|")[0]][1] += 1
            ok_all &= ok
        sent_full += ok_all
        pairs.append(errs(r["ref"], D[m][r["id"]]))
    res["dev"][m] = {"term_hits": hit, "terms": tot, "hit_pct": round(100 * hit / tot, 1), "sentences_all_terms": sent_full,
                     "sentences": len(dev), "wer": round(wer([p for p in pairs if p]), 2),
                     "by_voice": {v: f"{a}/{b}" for v, (a, b) in byv.items()},
                     "missed_terms": {t: f"{a}/{b}" for t, (a, b) in sorted(byterm.items()) if a < b}}
json.dump(res, open(out / "results.json", "w"), indent=1)
print(json.dumps(res, indent=1))
