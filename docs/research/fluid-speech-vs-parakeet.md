# Fluid Speech Pro / Mini vs Parakeet TDT 0.6B v3 int8

Research for issue 103 (the pick it tests is in issue 91). Measured 2026-12-19 on one Apple M5 Max (68 GB), macOS, sherpa-onnx 2.0.4, onnxruntime 1.32.0, 6 threads, CPU only.

## Answer

**Stay on the baseline (Parakeet v3 int8 in sherpa-onnx) for now. Fluid Speech Pro is a safe drop-in later; Mini is not a drop-in.**

- **Accuracy gain is real but sits in meeting-style speech, not in dictation or developer words.** Pooled over 850 human-speech clips, WER is 5.87 % (baseline), 5.05 % (Pro), 5.37 % (Mini); Pro's paired 95 % interval against the baseline is −1.24 to −0.45 points. Almost all of it is the spontaneous set (AMI): 11.77 → 9.43. On read speech the gain is small (LibriSpeech 1.90 → 1.63; FLEURS 6.45 → 6.04, interval includes 0). On 50 developer sentences × 5 `say` voices (synthetic), term hits are 80.8 % / 81.9 % / 80.6 %, which is noise (Pro fixed 14 term-hits the baseline missed and lost 7).
- **Pro costs 3.6× the latency** (median 281 ms for 5.8 s, 555 ms for 17.7 s, 1027 ms for 35.6 s; baseline 77 / 219 / 473). Against the prototype's "under 500 ms" goal (its docstring), Pro is over by 17.7 s of speech. Size is +129 MB (801 vs 672 MB); memory is lower (resident 1.6 GB vs 2.7 GB on the long clip).
- **Pro loads in stock sherpa-onnx from PyPI with the same call as the baseline** (only file names change). **Mini does not**: sherpa-onnx exits with `'vocab_size' does not exist in the metadata`, and its graphs have a different layout. It runs in plain onnxruntime with ~150 lines of our own code (feature extraction, chunked front end, TDT greedy loop). Mini is 300 MB and sits between the two on speed (215 / 331 / 547 ms) and accuracy; it does not beat the baseline's simplicity.
- **The case that would flip this**: real developer speech where the baseline fails ("pop-up" → "Papa B"). I could not test it (no real recordings allowed). `say` reads "daemon" like "demon", so that word is mostly unanswerable in the synthetic set (hits 3/25 baseline, 8/25 Pro, 5/25 Mini). Rerun with a few consented recordings before deciding; the scripts are in `docs/research/fluid-speech-vs-parakeet/`.
- **License**: all three are CC BY 4.0 (the baseline is NVIDIA's weights). Shipping Pro needs one more credit line than the baseline: see License.

## Results

Same audio, same normalisation, same threads for all models. Baseline = `sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8` as in the daemon prototype.

| | Baseline (Parakeet v3 int8) | Fluid Speech Pro (int8) | Fluid Speech Mini |
|---|---|---|---|
| **Runs in stock sherpa-onnx from PyPI** (2.0.4, `from_transducer`, `model_type="nemo_transducer"`) | yes | **yes**, same args, own file names | **no**: `exit(-1)`, `'vocab_size' does not exist in the metadata`; runs in onnxruntime 1.32 with own code |
| **WER %: LibriSpeech test-clean** (300 clips, 6,120 words, read) | 1.90 | 1.63 (−0.27, CI −0.46…−0.10) | 1.63 (−0.27, CI −0.46…−0.08) |
| **WER %: AMI IHM test** (300 clips, 3,584 words, meeting, spontaneous) | 11.77 | **9.43** (−2.34, CI −4.00…−1.10) | 10.69 (−1.08, CI −2.46…+0.11) |
| **WER %: FLEURS en_us test** (250 clips, 5,317 words, read, Wikipedia-style) | 6.45 | 6.04 (−0.41, CI −0.92…+0.12) | 6.07 (−0.38, CI −0.85…+0.06) |
| **WER %: all 850 human clips** (15,021 words) | 5.87 | **5.05** (−0.82, CI −1.24…−0.45) | 5.37 (−0.50, CI −0.89…−0.15) |
| **Developer terms, synthetic** (640 term slots: 50 sentences × 5 voices) | 517 hits, 80.8 % | 524, 81.9 % | 516, 80.6 % |
| ... sentences with every term right (of 250) | 138 | 144 | 139 |
| ... WER % on those 250 sentences | 7.48 | 7.28 | 7.48 |
| ... "pop-up" heard right (20 slots) | 20 | 20 | 20 |
| ... "daemon" heard right (25 slots; `say` says "demon") | 3 | 8 | 5 |
| **Speed, median / max ms: 5.8 s clip** (60 runs each) | 77 / 84 | 281 / 344 | 215 / 242 |
| ... 17.7 s clip | 219 / 250 | 555 / 626 | 331 / 401 |
| ... 35.6 s clip | 473 / 510 | 1027 / 1271 | 547 / 664 |
| **Size on disk** (files loaded) | 672 MB | 801 MB | 300 MB |
| **Peak memory, separate process** (max resident / peak footprint), 5.8 s clip | 2.02 GB / 1.99 GB | 0.95 GB / 0.27 GB | 0.57 GB / 0.28 GB |
| ... 35.6 s clip | 2.69 GB / 2.67 GB | 1.63 GB / 0.94 GB | 0.67 GB / 0.37 GB |
| **License** | CC BY 4.0 (NVIDIA) | CC BY 4.0 (FluidVoice; built on NVIDIA + Moondream) | CC BY 4.0 (same chain) |

CI = paired bootstrap 95 % interval of (model WER − baseline WER) over clips, 2,000 resamples. An interval that excludes 0 is a difference beyond clip-sampling noise; it says nothing about other audio.

What the AMI gain is: the baseline often transcribes other people talking behind the headset speaker (insertions such as "…it always make me feel bad because when I go to bed…" where the reference is "so if you can work on it that and then like no actually not"). Pro mostly drops that. FluidVoice says Mini and Pro are trained to follow the main voice. That helps in an office, and does not show up on clean read speech.

Checked against the makers' claims: Pro's card says 14 % fewer English errors than Parakeet v3 on the Open ASR Leaderboard; here, 14 % fewer pooled (5.87 → 5.05), but that is driven by AMI. Mini's card says 4.54 vs 4.86 average (7 % fewer) on its eight sets; here 8 % fewer pooled (5.87 → 5.37). The direction and rough size of the claims hold on a small independent sample; the absolute WERs are not comparable to the leaderboard's (different clips, my normaliser, my sample).

## Method

**Models.** Baseline: the folder the daemon uses, read only, loaded as in `prototypes/speak-loop/daemon.py` (`OfflineRecognizer.from_transducer(encoder, decoder, joiner, tokens, model_type="nemo_transducer", num_threads=6)`, `create_stream` / `accept_waveform` / `decode_stream`). Pro: `FluidVoice-Labs/fluid-speech-pro-onnx`, the int8 non-clean files (`encoder-model.int8.onnx` + `.data`, `decoder.int8.onnx` + `.data`, `joiner.int8.onnx` + `.data`, `vocab.txt`), same call. Mini: `FluidVoice-Labs/fluid-speech-mini-onnx` (`frontend.onnx`, `encoder.onnx` + `.data`, `decoder.onnx`, `joint.onnx`, `tokenizer.json`, `mel_filters.npy`, `config.json`). All downloads were checked against the SHA-256 that the Hugging Face API lists for the large files. Clean mode (filler removal) was not used: it edits text.

**Load test (item 1).** `sherpa-load-probe.txt` lists the ONNX inputs, outputs and metadata of every graph and the exact sherpa-onnx error for Mini. Why Mini fails: sherpa-onnx's NeMo transducer loader (`sherpa-onnx/csrc/offline-transducer-nemo-model.cc`, `InitEncoder`) reads `vocab_size`, `subsampling_factor`, `normalize_type`, `pred_rnn_layers`, `pred_hidden` from the encoder's ONNX metadata and expects encoder inputs `audio_signal` / `length`, a decoder with `targets` / `target_length` / `states.1`, and a joiner `encoder_outputs` / `decoder_outputs`. Mini's graphs have no metadata and a different split: `frontend.onnx` (conv subsampling, run in 50-frame chunks) → `encoder.onnx` (`hidden_states`, `length`) → `decoder.onnx` (`token`, `h_in`, `c_in`) → `joint.onnx` (`encoder_frame`, `decoder_out`), with the mel features computed outside. Pro and the baseline have the same I/O names and the same metadata keys; Pro's metadata even says "Its extra frame block is part of this encoder graph". What would run Mini: onnxruntime with FluidVoice's `transcribe.py` (needs onnxruntime, numpy, soundfile), or a new Mini model class in sherpa-onnx. I did not run their `transcribe.py` (rule: no code from model repos); `asr.py` here is my own re-implementation from reading it. I did not verify it token for token against theirs; its WERs match their claims in direction and size. Pro's external `.data` files load because the desktop Python path builds the session from the file path (`offline-transducer-nemo-model.cc`, first constructor); only the Android/HarmonyOS asset-manager constructor reads the model as a memory buffer.

**Human speech (item 2).** Fixed samples, `random.Random(0)`, from sorted ids:
- LibriSpeech test-clean (read audiobooks; CC BY 4.0; `openslr/librispeech_asr`): 300 clips, 1.0–30 s, ≥ 3 words, 37.9 min.
- AMI IHM test, headset mics (spontaneous multi-speaker meetings, with disfluencies and crosstalk; CC BY 4.0; `edinburghcstr/ami`, test shard 0 of 4 only): 300 clips, 1.5–30 s, ≥ 3 words, 18.5 min.
- FLEURS en_us test (read sentences, technical-ish Wikipedia text; CC BY 4.0; `google/fleurs`): 250 clips, 40.0 min.

Total 850 clips, 1.6 h. Text normalisation for every model and reference: Whisper's `EnglishTextNormalizer` (`whisper-normalizer` 1.0.1; the Open ASR Leaderboard uses the same one), WER from `jiwer` 4.0.0. A licensed set of spontaneous *developer* speech was not practical to find: AMI is the spontaneous set (office meetings, not code talk), FLEURS the read set with technical vocabulary. Earnings-22 (business calls) has no license field on its Hugging Face card, so I left it out.

**Developer vocabulary (item 3, synthetic).** `dev_sentences.json`: 50 sentences a developer would dictate to a coding agent (daemon, pop-up, pytest, regex, async, uv, ruff, mypy, lockfile, repo, CLI flags said as "dash dash verbose", …), each with 1–4 terms and accepted spellings. Rendered by macOS `say` with five voices (Samantha, Daniel, Karen, Rishi, Eddy US), written to 16 kHz WAV files, never played. A term is a hit if its normalised form appears as whole words in the normalised output ("pop up" or "popup" for pop-up). This is **weaker evidence than human speech**: one TTS engine, clean audio, no accents or hesitation, and `say` mispronounces some terms (it says "demon" for daemon, "pie test" for pytest), so a model can only hit those by guessing the spelling. Paired against the baseline, Pro gained 14 term-hits (daemon 5, dataclass 2, os path 2, …) and lost 7; Mini gained 13 and lost 14. Treat the three as tied.

**Speed (item 4).** One fresh process per model and clip, model warm (3 untimed runs), then 20 timed runs, 6 threads; three rounds in different model orders (A: base, pro, mini; B: mini, pro, base; C: pro, base, mini), so each cell has 60 runs. The clips are `say` renderings (Samantha) of the daemon bench's sentence repeated 1, 3 and 6 times: 5.75 s, 17.68 s and 35.57 s (the ticket's 6 / 19 / 38 s; `say -r` would not slow it further). Same WAV for every model. Timing covers the whole `transcribe` call: for sherpa that includes its C++ feature extraction; for Mini it includes my numpy mel features (a native front end might be faster; not measured). The baseline reproduces the ticket's M5 Max figures (77 / 219 / 473 vs 77 / 217 / 491 ms). **Noise**: the Mac was in use. Load average was 6–9 throughout (my own earlier jobs had pushed it to 28 before; the speed runs started after it fell). Per-round medians differ by up to 13 % (baseline 6 s: 69 / 78 / 78 ms; round A ran at lower load); ordering and ratios were the same in all three rounds, so I kept all rounds and report pooled medians and the worst single run. Per-round figures are in `summary.txt`, raw runs in `raw/`.

**Size and memory (item 5).** Size is the sum of files each model loads. Memory is `/usr/bin/time -l` on a fresh `asr.py <model> bench <clip> 3 0` process (load, 3 runs, no warm-up): "maximum resident set size" and "peak memory footprint". Resident includes memory-mapped weights, so it overstates the baseline and Pro compared with their footprint; footprint is closer to what the process really holds. Both are given. Memory depends on clip length (attention), so there are two clips.

**Linux and Windows (not tested).** Only this Mac was available.
- sherpa-onnx 2.0.4 has PyPI wheels for CPython 3.12 and 3.13 on macOS (arm64, x86_64, universal2), Linux (`manylinux2014` x86_64 and aarch64) and Windows (win_amd64, win_arm64). So the baseline and Pro should load the same way there; the external `.data` files load from the same folder on any desktop OS by the source reading above.
- Mini needs only onnxruntime (1.32 has cp313 wheels for Linux x86_64 and aarch64 and Windows amd64 and arm64) and its README says it was tested with ONNX Runtime 1.31 on Linux, Windows and macOS; the packed low-bit weights run through ONNX Runtime's `MatMulNBits` operator. Its README also names the ONNX build as "for Windows and Linux", with Core ML for Mac.
- Pro's README says "on a Mac, onnx-asr picks Core ML by default" and that its int8 build is the smaller download, not the faster one, on the M5 Max (about 26× real time int8 vs 54× fp32). I did not test fp32 (2.67 GB), which the README says is about twice as fast on this chip. That would shrink the latency gap but not the 2.67 GB size. Speed on x86 is unknown.

## License (item 6)

None of the three model cards asks for more than CC BY 4.0 itself, except that FluidVoice sets a credit string. What an app that ships the weights must do:

**CC BY 4.0, section 3(a)(1)** (`creativecommons.org/licenses/by/4.0/legalcode.txt`): "If You Share the Licensed Material (including in modified form), You must: a. retain the following if it is supplied by the Licensor with the Licensed Material: i. identification of the creator(s) of the Licensed Material and any others designated to receive attribution, in any reasonable manner requested by the Licensor […]; ii. a copyright notice; iii. a notice that refers to this Public License; iv. a notice that refers to the disclaimer of warranties; v. a URI or hyperlink to the Licensed Material to the extent reasonably practicable; b. indicate if You modified the Licensed Material and retain an indication of any previous modifications; and c. indicate the Licensed Material is licensed under this Public License, and include the text of, or the URI or hyperlink to, this Public License." Section 3(a)(2): "You may satisfy the conditions in Section 3(a)(1) in any reasonable manner based on the medium, means, and context in which You Share the Licensed Material. For example, it may be reasonable to satisfy the conditions by providing a URI or hyperlink to a resource that includes the required information."

**Fluid Speech Pro / Mini** (`NOTICE` in both ONNX repos, and the cards):
> Copyright (c) 2026 FluidVoice. Licensed under CC BY 4.0 (see LICENSE).
> This model is built on: NVIDIA Parakeet TDT 0.6B v3 (https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), CC BY 4.0, NVIDIA Corporation. Moondream Parakeet Ultra (https://huggingface.co/moondream/parakeet-ultra), CC BY 4.0, Moondream.
> Attribution for use: "Fluid Speech Pro by FluidVoice. Built on NVIDIA Parakeet TDT 0.6B v3 and Moondream Parakeet Ultra."

(Mini's NOTICE has "Fluid Speech Mini by FluidVoice." in the same sentence and adds "The decoder and joint network are Parakeet Ultra's.") The card: "CC BY 4.0. If you use the model, please credit it as **Fluid Speech Pro by FluidVoice**." The repos ship the CC BY 4.0 text as `LICENSE` and the notice as `NOTICE`: bundle both with the weights.

**NVIDIA Parakeet TDT 0.6B v3** (card): "GOVERNING TERMS: Use of this model is governed by the CC-BY-4.0 license." and "Use Case Restrictions: Abide by CC-BY-4.0 License". No attribution wording beyond the license. **Moondream Parakeet Ultra** (card): "License is CC-BY-4.0, same as the original." and "Based on parakeet-tdt-0.6b-v3 by NVIDIA." Again no extra wording.

**So, for vox** (my reading, not legal advice): keep creator name, copyright notice, the license link and the model link for each model in the chain; say the weights were modified (int8/ONNX conversion by sherpa-onnx or FluidVoice, and fine-tuning for Pro/Mini); show FluidVoice's attribution string verbatim if Pro or Mini ships. The baseline today needs the same duties for NVIDIA's model (it is a converted copy; the sherpa-onnx folder's README has an Attribution section: "The weights are NVIDIA's parakeet-tdt-0.6b-v3, trained by NVIDIA and licensed under CC BY 4.0. This ONNX export was produced by the sherpa-onnx project […]. NVIDIA does not endorse this package."). Putting these in an About screen or a `THIRD_PARTY_NOTICES` file next to the weights fits 3(a)(2).

Not a candidate, already settled: FluidVoice's cleanup model (licensed for official FluidVoice apps only).

## Limits

- No real developer speech and no recordings of the user: the "Papa B" case is untested. The synthetic set is TTS, one engine; `say` misreads "daemon" and "pytest".
- AMI is meeting speech with crosstalk, not dictation to a close microphone; it is where Pro wins. LibriSpeech and FLEURS are read speech. Neither is how a developer prompts an agent. Samples are 250–300 clips per set, and AMI comes from one of the test set's four shards.
- Mini ran through my own implementation, not FluidVoice's script; I did not compare output token for token.
- Speed is one Mac under load (6–9), CPU only; no Core ML or GPU provider was tried. Baseline sherpa-onnx feature extraction is native; Mini's is numpy. Linux and Windows: untested, see above.
- WER uses the Whisper normaliser, which treats numbers, spelling variants and fillers leniently; it hides some differences (for example "uh" removal) and so is the same for all models, not exact.
- The doc is dated 2026-12-19; Pro and Mini are weeks old (Pro's card: "Hugging Face, November 2026").

## Reproduce

Files are in `docs/research/fluid-speech-vs-parakeet/`: `asr.py` (one model per process; `transcribe`, `bench`, `load`), `prep_data.py`, `gen_say.py` + `dev_sentences.json`, `score.py`, `bench.sh`, `mem.sh`, `summary.py`; results in `results.json` and `summary.txt`; raw timings in `raw/`.

```sh
uv venv -p 3.12 venv && uv pip install -p venv/bin/python sherpa-onnx==2.0.4 onnxruntime==1.32.0 soundfile numpy jiwer soxr psutil whisper-normalizer pyarrow
hf download FluidVoice-Labs/fluid-speech-pro-onnx --include "*int8*" --include vocab.txt --include config.json --include LICENSE --include NOTICE --exclude "*clean*" --local-dir dl_pro
hf download FluidVoice-Labs/fluid-speech-mini-onnx --exclude "assets/*" --exclude transcribe.py --local-dir dl_mini
export VOX_PRO_DIR=$PWD/dl_pro VOX_MINI_DIR=$PWD/dl_mini      # VOX_BASE_DIR defaults to the daemon's cache folder
# datasets: data_libri/test.clean.parquet (openslr/librispeech_asr all/test.clean/0000.parquet),
#           data_ami/test0.parquet (edinburghcstr/ami ihm/test-00000-of-00004.parquet),
#           data_fleurs/test.tar.gz + test.tsv (google/fleurs data/en_us)
venv/bin/python -I prep_data.py $PWD human                                  # 850 clips + human/manifest.jsonl
venv/bin/python gen_say.py dev_sentences.json say_dev                       # 250 files, written, not played
# say_dev/manifest.jsonl = one JSON line per entry of say_dev/manifest.json
for m in base pro mini; do
  venv/bin/python -I asr.py $m transcribe human/manifest.jsonl out/$m.human.jsonl
  venv/bin/python -I asr.py $m transcribe say_dev/manifest.jsonl out/$m.dev.jsonl
done
venv/bin/python -I score.py human/manifest.jsonl say_dev/manifest.json out  # WER, CIs, term hits -> out/results.json
# speed clips: say -v Samantha -r 150 -o bench/b{1,3,6}.wav --data-format=LEI16@16000 "<daemon bench line> x1, x3, x6"
zsh bench.sh A base pro mini; zsh bench.sh B mini pro base; zsh bench.sh C pro base mini
zsh mem.sh bench/b1.wav; zsh mem.sh bench/b6.wav
venv/bin/python -I summary.py $PWD
```

The daemon bench line is `Refactor the daemon so the inbox survives a restart, then run the tests and tell me what broke. `. Run the speed steps with the machine otherwise idle.

## Sources

- Issue 103 and issue 91, `jeffrichley/vox`; `prototypes/speak-loop/daemon.py` on `prototype/speak-loop` (`load_model`, `transcribe`, `bench`).
- Fluid Speech Pro ONNX: https://huggingface.co/FluidVoice-Labs/fluid-speech-pro-onnx (README, NOTICE, LICENSE, `config.json`, file list and SHA-256 from the Hub API).
- Fluid Speech Mini ONNX: https://huggingface.co/FluidVoice-Labs/fluid-speech-mini-onnx (README, NOTICE, `transcribe.py` read, not run, `config.json`).
- NVIDIA Parakeet TDT 0.6B v3: https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3. Moondream Parakeet Ultra: https://huggingface.co/moondream/parakeet-ultra.
- CC BY 4.0 legal code: https://creativecommons.org/licenses/by/4.0/legalcode.txt.
- sherpa-onnx loader: https://github.com/k2-fsa/sherpa-onnx/blob/master/sherpa-onnx/csrc/offline-transducer-nemo-model.cc; wheels: https://pypi.org/project/sherpa-onnx/2.0.4/; onnxruntime wheels: https://pypi.org/project/onnxruntime/1.32.0/.
- Data: https://huggingface.co/datasets/openslr/librispeech_asr (CC BY 4.0), https://huggingface.co/datasets/edinburghcstr/ami (CC BY 4.0), https://huggingface.co/datasets/google/fleurs (CC BY 4.0). Open ASR Leaderboard (text normaliser, claims): https://huggingface.co/spaces/hf-audio/open_asr_leaderboard.
