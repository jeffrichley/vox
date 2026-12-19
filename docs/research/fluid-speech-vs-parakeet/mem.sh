#!/bin/zsh
# usage: mem.sh <bench/bN.wav>
# Peak memory per model, one fresh process each: load, then transcribe the clip 3 times (no warm-up run).
# macOS /usr/bin/time -l reports "maximum resident set size" (bytes) and "peak memory footprint" (bytes).
clip=$1
for m in base pro mini; do
  /usr/bin/time -l venv/bin/python -I asr.py $m bench $clip 3 0 > /dev/null 2> out/mem_${m}_$(basename $clip .wav).txt
  echo "$m $clip: $(grep -E 'maximum resident|peak memory footprint' out/mem_${m}_$(basename $clip .wav).txt | tr -s ' ' | tr '\n' ';')"
done
