# Release checklist

Before merging a release PR:

1. `just check` is green on main.
2. On the M5 Max, run `just bench`, then `just bench-bars`. A miss blocks the release.
   The spec's bars, key release to paste, on the real models:
   - clips up to 20 s: p50 ≤ 150 ms, p90 ≤ 250 ms
   - clips 20–40 s: p90 ≤ 600 ms

   Use Jeff's recorded clip set (`just bench <folder>`) once it exists (#124); the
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

### Larger sets from an open dataset

Three opt-in sets, all from LibriSpeech, each fetched into the gitignored `.bench-cache`
(archives in `.bench-cache/archives`, downloaded once and checked against a pinned
sha256) and run with `just bench .bench-cache/<set>`. Every run writes its own
`bench-<set>-result.json`, never the `bench-result.json` that `just bench-bars` reads, so
each prints the same p50 and p90 by bucket plus the word error rate per bucket. The
recipes take positional arguments only: `just bench <clips> <out>` to pick another `out`.

- `just bench-data` (`librispeech`): test-clean (330 MiB), a seeded sample of 320 clips,
  40 in each five-second band from 0 to 40 s. test-clean has few utterances over 20 s,
  so the 20-40 s clips join consecutive utterances of one chapter, 0.3 s of silence
  between, texts joined.
- `just bench-data-unbroken` (`unbroken`): the same archive, 120 clips of 10-40 s, 20 in
  each band. Every utterance has its silent ends trimmed and any silence inside it cut to
  0.2 s, and consecutive utterances join with 0.1 s between, so no pause of the 0.5 s
  that cuts a segment (#145) gives the Dictation a place to transcribe early. It measures
  release-time latency on unbroken speech, the weak spot of transcribing while the key
  is held.
- `just bench-data-other` (`other`): test-other (329 MiB), built like `librispeech`:
  LibriSpeech's harder half, with speakers who are more accented and recordings that are
  noisier or poorer. It is read English, so it does not stand in for a Common Voice style
  crowd-sourced set, which needs a sign-in.

They are second views with far more speakers and text than Jeff's clips. None is a
gate: `just bench-bars` and the checklist above stay on Jeff's clips. The audio is never
committed.

LibriSpeech: Panayotov, Chen, Povey, Khudanpur, "LibriSpeech: an ASR corpus based on
public domain audio books", ICASSP 2015, https://www.openslr.org/12/. Licensed CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).
