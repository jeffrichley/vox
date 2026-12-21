# Release checklist

Before merging a release PR:

1. `just check` is green on main.
2. On the M5 Max, run `just bench`, then `just bench-bars`. A miss blocks the release.
   The spec's bars, key release to paste, on the real models:
   - clips up to 20 s: p50 ≤ 150 ms, p90 ≤ 250 ms
   - clips 20–40 s: p90 ≤ 600 ms

   Use Jeff's recorded clip set (`just bench clips=<folder>`) once it exists (#124); the
   synthetic set in `bench/clips` is the stand-in until then.
3. Merge the release PR (see CLAUDE.md, "Releasing").

## The bench

`just bench` replays a clip set through a real Daemon on the real models, with a simulated
key release, timed to the paste call; about 15 s, no person. It is not part of
`just check`, which never loads a model. It reports p50 and p90 for clips up to 20 s and
for 20–40 s, plus the Daemon's startup time (models loaded, already downloaded).

A clip set is a folder of 16 kHz mono 16-bit WAV files and a `manifest.json` mapping each
file name to the words spoken in it. `bench/clips` is the synthetic set (macOS `say`).
Changing which set runs needs no code change.

The `bench` workflow runs on a GitHub Mac runner for pull requests: it runs the bench on
the PR and on main in the same job, and fails when any bucket's p50 is more than 25%
slower than main's (`just bench-compare`). Both runs share one machine, so runner speed
cancels out; the absolute bars are only for the M5 Max.
