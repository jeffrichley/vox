"""Write `say` output to WAV files (16 kHz mono int16). Nothing is played aloud (-o writes to a file).
usage: gen_say.py sentences.json outdir"""
import json
import subprocess
import sys
from pathlib import Path

VOICES = ["Samantha", "Daniel", "Karen", "Rishi", "Eddy (English (US))"]
sents = json.load(open(sys.argv[1]))
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
rows = []
for vi, v in enumerate(VOICES):
    for si, (text, terms) in enumerate(sents):
        f = out / f"v{vi}_s{si:02d}.wav"
        subprocess.run(["say", "-v", v, "-o", str(f), "--data-format=LEI16@16000", text], check=True)
        rows.append({"id": f.stem, "audio": str(f), "ref": text, "terms": terms, "voice": v})
json.dump(rows, open(out / "manifest.json", "w"), indent=0)
print(len(rows), "files")
