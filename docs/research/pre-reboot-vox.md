# What the pre-reboot vox had

Ticket: #87 (map #81). Sources: git tag `pre-reboot` (= `d721768`, tagged 2026-12-18), its history (77 commits, 2026-03-17 → 2026-11-09), closed issues/PRs on jeffrichley/vox. Paths below are `pre-reboot:<path>`.

## Summary

- A **Python 3.12 desktop CLI/GUI** (~6.3k src lines, ~6.1k test lines) published as `vox-core` on PyPI (command `vox`). Hold-a-hotkey (Push-to-talk) or tap-a-hotkey (Continuous dictation) → local faster-whisper → text to clipboard / paste / typed into focused window.
- **Windows-first in practice.** CI ran ubuntu/macos/windows, and PyInstaller builds shipped for all three, but the only OS-specific logic is Windows (GetAsyncKeyState reconcile, tray notifications "Windows notification"). macOS/Linux "trust key events only" (README). No evidence in history of a real-world macOS dictation test; no macOS issues filed.
- **No agent integration at all.** Despite the pyproject description ("injects into active workflow or agent pipeline"), the code has only clipboard/paste/type injection. No API, no MCP, no stdout/pipe mode, no daemon. Agent interface is a blank slate.
- **Single-user, no business layer**: MIT, no licensing, no telemetry, no accounts, no LLM post-processing, no dictionary/snippets/app-awareness.
- Worth carrying: the *behaviour spec* for Continuous dictation (Pause-commit, junk guard, idle auto-off, FIFO injection, never-fail-silently), the Silero-via-faster-whisper VAD trick, clipboard-restore logic, the glossary. Worth dropping: Python-only GUI stack (Tk + pystray + pynput), the 45 KB settings window, Windows-shaped assumptions.

## Features (README, `docs/dev/status.md`)

| Feature | Notes | Source |
|---|---|---|
| Push-to-talk | global hotkey hold; start/end audio cues (preloaded MP3s, configurable volume) | `README.md`, `src/vox/audio_cues.py` |
| Continuous dictation | own toggle hotkey (default `ctrl+alt+d`, #48 changed from spec's `ctrl+alt+space` to avoid Claude Code clash); Commit on Pause (default 1.0 s); trailing space; FIFO ordered injection; idle auto-off (5 min); mic-stall detection (2 s); junk guard (<0.3 s speech dropped, Whisper segments `no_speech_prob > 0.6` dropped); modifier-key wait up to 2 s before inject; refuses to start in clipboard-only mode | issue #31 spec, `src/vox/continuous/session.py` |
| Injection modes | `clipboard` (default), `clipboard_and_paste` (Ctrl+V via pynput; restores previous clipboard text after ~150 ms, text-only), `type` (char-by-char via pynput) | `src/vox/inject/*`, PR #7, #45 |
| Settings | Tk window, autosave, key-capture, env-override warnings; TOML at `~/.vox/vox.toml` + `VOX_*` env overrides | `src/vox/gui/settings_window.py`, PR #9 |
| Shell UX | Stop window or system tray (pystray) with state tooltip + error notification | `src/vox/gui/tray.py`, `stop_window.py` |
| Commands | `vox` / `vox run`, `vox settings`, `vox devices`, `vox test-mic` | `src/vox/cli.py` |
| Distribution | PyPI (`uvx vox-core`), unsigned PyInstaller onedir zips for win/mac/linux per release, release-please | `README.md`, `.github/workflows/build-release-assets.yml` |

Not present: partial/streaming text (#46, closed *not planned* at reboot), multi-language/model switching UI, LLM cleanup, voice commands, history, dictionary, per-app behaviour, agent hooks, auto-update, signing/notarization, onboarding for OS permissions beyond README text.

## Architecture

- Layout: `capture/` (sounddevice, 16 kHz mono; `stream.py`), `transcribe/` (faster-whisper wrapper), `continuous/` (Silero VAD adapter + session state machine), `hotkey/` (pynput listener, modifier tracker), `inject/` (pyperclip + pynput), `gui/` (Tk settings, Stop window, pystray tray), `config.py` (pydantic, TOML+env, 25 KB), `commands.py` (25 KB orchestration), `cli.py` (Typer, lazy imports so PyInstaller `--help` is headless-safe — fixes `5762345`, `e4f53e4`, `c7060cb`).
- Threading: hotkey listener thread, audio callback, separate processor/commit thread; transcription kept off the mic callback; Continuous queues Utterances and injects FIFO (`continuous/session.py`).
- VAD: reuses the Silero ONNX model **bundled with faster-whisper** via a streaming adapter (512-sample frames, 64-sample context; contract-checks ONNX input names `input/h/c`, pinned `faster-whisper>=1.2.1`) — no extra dependency (`continuous/vad.py`, #33). Brittle to faster-whisper internals.
- Transcription is **batch per Utterance**: `WhisperModel.transcribe` after Pause/release. Default model `base`, CPU float32; CUDA optional. Model auto-downloaded from Hugging Face on first run.
- Surfaces vs Engine: not separated. `commands.py` + `hotkey/register.py` + GUI are entangled; the "Engine" (capture→VAD→transcribe) is reusable in shape but has no public API.

## Dependencies (`pyproject.toml`, `uv.lock`)

Runtime: `faster-whisper` (→ ctranslate2, onnxruntime, tokenizers, huggingface-hub), `av`, `numpy`, `sounddevice` (needs PortAudio), `pynput`, `pyperclip`, `pystray`, `pillow`, `pydantic`, `typer`, `rich`; Tk from stdlib. Heavy (ctranslate2/onnx/model download), Python-bound, PyInstaller needed to ship. `pyobjc-*` appears in lock only transitively (pynput on macOS). Dev gate: ruff, mypy, pylint, bandit, vulture, xenon/radon, darglint, docstr-coverage, pytest + drill-sergeant, pip-audit.

## What worked

- Continuous dictation shipped as a full vertical (spec #31 → 10 tickets #32–#41, ~10 PRs in 2 days, 2026-09-16/18) — a well-grilled spec with 36 user stories; detailed edge-case behaviour is the most valuable artefact.
- Release pipeline: release-please → PyPI Trusted Publisher → cross-OS PyInstaller assets (v0.2.0–0.2.5 in Mar–May 2026).
- Tests: ~1:1 test:src, 3-OS CI matrix, real PortAudio on Linux via PulseAudio null sink (PR #70), live Silero integration test.
- Clipboard restore, never-silent-failure, modifier-wait: concrete lessons for any inject path.
- Glossary discipline (`CONTEXT.md`: Push-to-talk, Continuous dictation, Utterance, Pause, Commit, Injection) — reuse, mapped onto the new GLOSSARY (Dictation/Engine/Surface).

## What didn't

- **Release churn**: v0.2.0→0.2.3 in one day (2026-03-17/18): lazy-import fixes, release-please/PyPI workflow trial-and-error (`fcb3ca7`, `ecbc7f4`, `be8d6ea`, `1828767`, `81f12a0`).
- **CI rot while idle**: Ubuntu CI red from 2026-10-23 (#60: PortAudio needs a PulseAudio server on ubuntu-26.04), ruleset briefly disabled to merge #59; release-please `--merge` vs squash-only repo (#73).
- **Latency**: batch transcribe after Pause; #46 itself says it "feels laggy compared to products that show words as they go". Closed not planned at reboot.
- **Hotkey fragility**: Windows swallowed key-ups (Ctrl+Alt+Del, Win+L) needed physical-state reconcile; settings key-capture/rebind needed a dedicated fix (`cf5bace`). pynput global hooks need Accessibility/Input Monitoring on macOS (README mentions Accessibility only; Input Monitoring not documented — unverified, from general knowledge, not from the repo).
- **Injection limits**: text-only clipboard restore; slow paste consumers (Electron/RDP) race the 150 ms restore; `type` mode is char-by-char; no window tracking (text lands wherever focus is at Commit).
- **Packaging**: unsigned binaries (Gatekeeper/SmartScreen prompts), 3.7 MB icon PNG shipped in package, Tk UI (45 KB module) is heavy to maintain and looks non-native.
- **Not a product**: no pricing, onboarding, signing, auto-update, telemetry.

## Carry into the new Engine

Carry (as design/behaviour, not necessarily code):
1. Continuous-dictation semantics: Pause-commit, preroll (0.4 s), thresholds (speech 0.5 / silence 0.35), min-speech 0.3 s, FIFO ordering, idle off, mic-stall detect, trailing space.
2. Whisper hallucination filters (`no_speech_prob > 0.6`) and the empty-result path.
3. Silero VAD for endpointing (but depend on it directly, e.g. onnxruntime/silero, rather than reaching into faster-whisper internals).
4. Clipboard snapshot/paste/restore sequence and its documented limits; inject-after-modifiers-released rule.
5. Error-surface contract: every failure is a visible state, never silent; cues and state published to Surfaces.
6. Config layering idea (file < env), minus Tk.
7. Test approach: fakes for audio/VAD/hotkey + real-PortAudio CI job; 3-OS matrix from day one.

Drop / rethink:
- Tk settings + pystray + pynput as the Surface stack (macOS-native or cross-platform-UI choice belongs to #91/#86).
- Python-only packaging via PyInstaller if the Engine language changes.
- faster-whisper batch-only path if streaming/partials are a v1 requirement (#46 was the unrealised wish).
- Hard-coded hotkey default conflicts: `ctrl+alt+space` clashed with Claude Code and Wispr Flow (spec #31 stories 20; #48).

## Gaps for the map

- Nothing here informs agent integration or monetisation; both are greenfield.
- Reuse-vs-rewrite hinges on #91 (Engine language/shape): the behaviour spec transfers regardless; the code only transfers if Engine stays Python.
- No performance numbers (latency, WER, model-size tradeoffs) were recorded in the repo.
