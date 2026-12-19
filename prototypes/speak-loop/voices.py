#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["numpy", "sounddevice"]
# ///
"""PROTOTYPE, throwaway. Hear the stock voices and pick the one everyone gets.

./voices.py                 all of them, one by one
./voices.py alba george     only these
./voices.py --model english_18m_refl_2026-10   the half-size model
"""

import json
import sys

import voice as v

LINE = "The tests pass, but the release needs a decision from you. Should I tag it today?"

args = sys.argv[1:]
model = "english"
if "--model" in args:
    i = args.index("--model")
    model = args[i + 1]
    del args[i:i + 2]
tts = v.Voice(model=model)
kept = []
try:
    for n, name in enumerate(names := args or v.VOICES, 1):
        while True:
            tts.play(LINE, voice=name)
            key = input(f"{n}/{len(names)} {name:15} Enter = next, k = keep, r = again, q = stop: ").strip()
            tts.cut()
            if key != "r":
                break
        if key == "k":
            kept.append(name)
        if key == "q":
            break
finally:
    tts.quit()
print("kept:", json.dumps(kept))
