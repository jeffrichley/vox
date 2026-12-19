#!/bin/zsh
# usage: bench.sh <round-name> <model order...>   (needs VOX_PRO_DIR / VOX_MINI_DIR; run from the folder holding asr.py and bench/)
# One process per (model, clip): model warm (3 warm-up runs), 20 timed runs, 6 threads. Load average logged before each.
round=$1; shift
for m in "$@"; do
  for n in 1 3 6; do
    echo "load: $(sysctl -n vm.loadavg)" >> out/bench_$round.log
    venv/bin/python -I asr.py $m bench bench/b$n.wav 20 3 >> out/bench_$round.jsonl
  done
done
