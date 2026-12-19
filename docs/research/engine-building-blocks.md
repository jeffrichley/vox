# Cross-platform engine building blocks

Ticket: jeffrichley/vox#86 (map #81). Researched 2026-12-18 from primary sources (official repos, READMEs, model cards, OS vendor docs). Claims carry a source link. **[unverified]** = not confirmed from a primary source this session. Facts only; no language decision.

## TL;DR

- STT: whisper.cpp (MIT; Metal/CoreML/CUDA/Vulkan/CPU, all three OSes) is the one engine that spans every target with GPU where available. Parakeet is faster/more accurate on English/EU languages but its reference runtime (NeMo) is Linux/NVIDIA; on Mac it runs via MLX or CoreML (Apple-only), cross-platform only through ONNX (sherpa-onnx).
- Hotkeys/injection are the hard part, not STT. macOS and Windows have stable OS APIs. **Wayland has no universal answer**: global shortcuts need the portal (compositor-dependent) or the user binding a CLI command; injection needs wtype/dotool/libei.
- Handy (the main OSS cross-platform dictation app) is Tauri/Rust and shells out to external tools on Wayland, and tells users to bind compositor shortcuts to a CLI flag.
- Python can reach every block (see matrix), but the OS-integration layer (hotkey, injection, permissions) is thin ctypes/PyObjC/pynput territory with sharper edges (macOS permissions attach to the Python interpreter/app bundle) than Rust crates or native code.

## 1. Local STT runtimes

| Runtime | macOS | Linux | Windows | HW accel | License | Python? | Source |
|---|---|---|---|---|---|---|---|
| whisper.cpp | Intel+Arm | yes | MSVC/MinGW | CPU (AVX/NEON), Metal, Core ML (ANE, encoder), CUDA, Vulkan, HIP/ROCm, OpenVINO | MIT | No official binding; community: pywhispercpp, whispercpp.py | [README](https://github.com/ggml-org/whisper.cpp) |
| faster-whisper (CTranslate2) | not stated in README | yes | yes | CUDA 12 + cuDNN 9, CPU int8/fp32; no stated Apple GPU | README states none **[check repo LICENSE]** | native (`pip install faster-whisper`) | [README](https://github.com/SYSTRAN/faster-whisper) |
| NVIDIA Parakeet TDT 0.6b v3 (NeMo) | no (card lists Linux only) | yes, NVIDIA Volta/Ampere/Hopper/Blackwell | not listed | NVIDIA GPU | CC-BY-4.0 | NeMo (Python) | [model card](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) |
| parakeet-mlx | Apple Silicon only | no | no | MLX (Apple GPU) | Apache-2.0 | native (`pip install parakeet-mlx`) | [repo](https://github.com/senstella/parakeet-mlx) |
| mlx-whisper | Apple (MLX) | no | no | MLX | not stated on README page **[unverified]** | native (`pip install mlx-whisper`) | [README](https://github.com/ml-explore/mlx-examples/tree/main/whisper) |
| FluidAudio (Parakeet via CoreML) | yes, ANE | no | no | CoreML / Neural Engine | Apache-2.0 | Swift SDK; wrappers: RN/Expo, Rust/Tauri (fluidaudio-rs) | [README](https://github.com/FluidInference/FluidAudio) |
| sherpa-onnx (ONNX Runtime) | yes | yes | yes | CPU; NPUs (RKNN, QNN, Ascend…), Jetson GPU | not stated on README **[check LICENSE]** | Python, Rust, C, C++, Go, C#, Swift, JS… bindings | [README](https://github.com/k2-fsa/sherpa-onnx) |
| Apple Speech (built-in) | yes | no | no | system | system | via PyObjC **[unverified]** | listed as FluidVoice option, [FluidVoice README](https://github.com/altic-dev/FluidVoice) |

Model facts:
- Parakeet TDT 0.6b v3: 600M params, 25 European languages, Open ASR leaderboard avg WER ~6.3% (LibriSpeech clean 1.93%, other 3.59%), RTFx ~3333 as reported in its card metadata, ≥2 GB RAM. [card](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3)
- Whisper large-v3-turbo: MIT, ~809M params, decoder cut 32→4 layers, "way faster … minor quality degradation" (no multiplier stated), 99 languages. [card](https://huggingface.co/openai/whisper-large-v3-turbo)
- faster-whisper: "up to 4×" faster than openai/whisper; large-v2 13 min audio on RTX 3070 Ti: 2m23s (openai fp16) vs 1m03s (fp16) vs 59s (int8); small on CPU: 6m58s vs 2m37s (fp32) vs 1m42s (int8). [README](https://github.com/SYSTRAN/faster-whisper)
- Whisper (MIT) covers the widest language set; Parakeet v3 covers 25 EU languages only (no CJK).

Implications:
- One engine across all OSes with a single build: whisper.cpp (C/C++, any language via FFI) or sherpa-onnx (ONNX models incl. Parakeet, Whisper, SenseVoice, Moonshine; has Python and Rust bindings).
- Best-per-OS: Mac = Parakeet via CoreML/MLX (fast, Apple-only); Windows/Linux NVIDIA = faster-whisper or whisper.cpp CUDA; Windows/Linux non-NVIDIA = whisper.cpp Vulkan.
- FluidVoice itself ships many engines (Parakeet, Nemotron, Qwen3 ASR, Cohere Transcribe, Whisper, Apple Speech), so the Engine seam (GLOSSARY: Engine) is the right place to keep STT pluggable. [FluidVoice README](https://github.com/altic-dev/FluidVoice)

## 2. Global hotkeys (press and release, for push-to-talk)

| OS | Mechanism | Needs | Notes / source |
|---|---|---|---|
| Windows | `RegisterHotKey` (WM_HOTKEY) or low-level hook | none for RegisterHotKey | RegisterHotKey fails if combo taken; Win-key combos reserved for OS; the docs describe WM_HOTKEY (press) only, no release event, so hold-to-talk needs a hook or key-state polling **[inference]**. [MS docs](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-registerhotkey) |
| macOS | CGEventTap (listen-only → Input Monitoring; default tap → Accessibility) | Input Monitoring or Accessibility | Community reports: listen-only tap triggers Input Monitoring prompt; prompt shown once per install; app may need restart after grant. [Apple forum threads](https://developer.apple.com/forums/thread/828052) (forum, not official docs; Apple API pages did not render for me **[unverified]**). |
| Linux X11 | XGrabKey / XInput | none | pynput uses X; needs `$DISPLAY`. [pynput limitations](https://pynput.readthedocs.io/en/latest/limitations.html) |
| Linux Wayland | (a) xdg-desktop-portal GlobalShortcuts; (b) evdev/uinput (root/`input` group); (c) user binds compositor shortcut to a CLI command | portal support varies | Portal API: CreateSession/BindShortcuts, `Activated`/`Deactivated` signals; user approves via dialog. [portal doc](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.GlobalShortcuts.html). Backends: KDE and Hyprland support it; wlroots generally not; GNOME status conflicting (GNOME 48+ reported by one lib, not confirmed from GNOME) per [search](https://wiki.archlinux.org/title/XDG_Desktop_Portal) results **[unverified]**. pynput on Wayland only sees Xwayland apps. |

Libraries:
- Python: `pynput` (GlobalHotKeys, Listener; macOS needs trusted process, Linux X/uinput, Windows OK; no Wayland-native) [docs](https://pynput.readthedocs.io/en/latest/keyboard.html). Python Wayland portal wrapper exists (community) [codeberg](https://codeberg.org/marvin1099/python-global-shortcut-portal) **[unverified quality]**.
- Rust (Handy's choice): `tauri-plugin-global-shortcut`, `handy-keys`, `rdev` (rustdesk fork). [Handy Cargo.toml](https://github.com/cjpais/Handy/blob/main/src-tauri/Cargo.toml)

## 3. Microphone capture

| OS | Native API | Library |
|---|---|---|
| macOS | CoreAudio | cpal (Rust); PortAudio via `sounddevice` |
| Windows | WASAPI | cpal; sounddevice (bundled PortAudio DLL) |
| Linux | ALSA (PulseAudio/PipeWire via ALSA compat or cpal opt-in) | cpal (ALSA default; JACK, PipeWire, PulseAudio optional); sounddevice needs system `libportaudio` |

Sources: [cpal](https://github.com/RustAudio/cpal) (Apache-2.0); [python-sounddevice install](https://python-sounddevice.readthedocs.io/en/latest/installation.html): wheels bundle PortAudio on macOS/Windows, **not on Linux** (user installs libportaudio2).

Notes: Handy filters silence with Silero VAD and warns Bluetooth headset mics on macOS drop to low-quality bidirectional mode. [Handy README](https://github.com/cjpais/Handy). Resampling to 16 kHz mono is needed for most models (Handy uses `rubato`).

## 4. Text injection at the cursor

| OS | Options | Constraints |
|---|---|---|
| macOS | Synthesized key events (CGEvent) / paste (Cmd+V via clipboard) / Accessibility API text insert (FluidVoice "Smart Typing") | Needs Accessibility permission. [FluidVoice README](https://github.com/altic-dev/FluidVoice) |
| Windows | `SendInput` (keystrokes/unicode) or clipboard + Ctrl+V | **UIPI: cannot inject into higher-integrity (admin) apps**, and failure is not reported via return value or GetLastError. [MS docs](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput). Handy documents the same admin-app limit. |
| Linux X11 | xdotool, XTest, clipboard + Shift+Insert / Ctrl+V | works broadly |
| Linux Wayland | `wtype` (wlroots virtual-keyboard; not GNOME), `dotool` (uinput; needs `input` group), RemoteDesktop portal `NotifyKeyboardKeysym` or libei via `ConnectToEIS` (user consent dialog, restore tokens `persist_mode`), clipboard paste | Handy: wtype preferred on Wayland, dotool both, xdotool X11; falls back to enigo (limited on Wayland). [Handy README](https://github.com/cjpais/Handy); [RemoteDesktop portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html) |

Libraries:
- Rust `enigo`: Windows/macOS/X11 supported; Wayland and libei experimental, feature-gated. [README](https://github.com/enigo-rs/enigo)
- Python: `pynput` Controller (same limits as above; Windows: simulated keys not treated as physically held). [limitations](https://pynput.readthedocs.io/en/latest/limitations.html)
- Clipboard paste is the common fallback; Handy offers "Clipboard (Shift+Insert)" on Linux (sets clipboard and PRIMARY), "Reliable Paste" on macOS/Windows, and warns clipboard restore can race. [Handy README](https://github.com/cjpais/Handy)

## 5. Permissions per OS

| OS | Microphone | Hotkey | Injection | Other |
|---|---|---|---|---|
| macOS | TCC prompt; app needs `NSMicrophoneUsageDescription` (Info.plist), plus hardened-runtime audio-input entitlement if notarized **[from general knowledge; Apple page did not render]** | Input Monitoring (listen) | Accessibility (post events / AX) | Permission attaches to the app bundle; a script run from Python/terminal means the interpreter or terminal must be trusted (pynput: "whitelisting may require packaging your app"). [pynput limitations](https://pynput.readthedocs.io/en/latest/limitations.html) Needs a signed, packaged .app for good UX. |
| Windows | Settings → Privacy → Microphone (desktop apps) **[unverified]** | none for RegisterHotKey | none, except UIPI vs elevated targets | Handy: hotkey and paste don't work when an admin app is focused. |
| Linux X11 | none | none | none | |
| Linux Wayland | PipeWire portal for sandboxed apps (Flatpak) **[unverified]** | portal consent (GlobalShortcuts) or compositor config | portal consent (RemoteDesktop) or `input` group (dotool/uinput) | Handy: user must configure compositor shortcuts and install wtype/dotool. |

## 6. What Handy chose and why

Facts from [README](https://github.com/cjpais/Handy), [Cargo.toml](https://github.com/cjpais/Handy/blob/main/src-tauri/Cargo.toml), [CONTRIBUTING](https://github.com/cjpais/Handy/blob/main/CONTRIBUTING.md); MIT licensed (brand excluded):
- Tauri 2 shell: Rust backend, React/TypeScript frontend; Linux webview = WebKitGTK plus `gtk-layer-shell` overlay.
- STT: a single Rust crate `transcribe-cpp` runs every model (Whisper S/M/Turbo/Large, Parakeet V3, Parakeet Unified EN 0.6B GGUF). Backends per target: macOS arm64 = Metal; macOS x86_64 = CPU; Windows x86_64 and Linux = Vulkan (dynamic backends); Windows arm64 = CPU. Silero VAD filters silence.
- Hotkeys: `tauri-plugin-global-shortcut` + `handy-keys` + `rdev`. Wayland: no in-app global grab; user binds compositor shortcut to `handy --toggle-transcription`, or `pkill -USR2 -n handy`.
- Paste: `enigo` + external tools (xdotool, wtype, dotool), clipboard (arboard) with Shift+Insert default on Linux, objc2 pasteboard on macOS, Win32 on Windows.
- Mic: `handy-recorder` crate (cpal not listed directly), `rubato` resampling.
- Permissions: macOS mic + accessibility via `tauri-plugin-macos-permissions`.
- Why: CONTRIBUTING gives no rationale for Tauri/Rust; it states goals (simplicity, extensibility/forkability, privacy: "keep everything local and offline"). Reasons are therefore **not documented**; the choices are observable only.
- Known cost: Wayland and Windows-admin limits are documented as user-facing caveats, not solved.

Other reference point: FluidVoice (the competitor) is a native Swift app on macOS 15+; Windows beta, Linux "early beta", GPL-3.0 since 2026-02-23 (Apache-2.0 earlier); free with optional BYO-key cloud AI; support via GitHub Sponsors. [README](https://github.com/altic-dev/FluidVoice)

## 7. Implications for the Engine language (no decision)

| Block | Python | Rust | Native Swift/C#/C++ |
|---|---|---|---|
| STT whisper.cpp | community bindings (pywhispercpp) or faster-whisper (native pip) | `transcribe-cpp`/whisper-rs style crates (Handy) | direct C API |
| STT Parakeet | parakeet-mlx (Mac), NeMo (Linux/NVIDIA), sherpa-onnx (all) | sherpa-onnx Rust binding; FluidAudio Rust wrapper (Mac) | FluidAudio (Swift, Mac only) |
| Hotkey | pynput (no Wayland-native) | rdev/handy-keys/tauri plugin | OS APIs |
| Mic | sounddevice (Linux needs libportaudio) | cpal | OS APIs |
| Inject | pynput; shell out to wtype/xdotool | enigo; shell out on Wayland | OS APIs |
| Permissions UX | needs signed .app bundle wrapping Python on macOS (interpreter otherwise trusted) | normal app bundle | normal app bundle |

- Everything is reachable from Python, but macOS permission attachment and distribution (signed, notarized bundle containing an interpreter, PyPI `vox-core` vs a .app) are the friction. [pynput limitations](https://pynput.readthedocs.io/en/latest/limitations.html)
- Mac-only fastest path (Parakeet on ANE) is Swift/CoreML (FluidAudio) or MLX (Python-callable); a cross-platform ONNX path exists in sherpa-onnx (Python and Rust bindings).
- Wayland is the same problem in every language: it needs portals or external tools; the language does not fix it. The Engine's Surface can expose a CLI/IPC "toggle" command as Handy does.
- An Engine/Surface split (GLOSSARY) lets the STT Engine stay one language while platform Surfaces (hotkey, injection, permissions UI) are native per OS.

## Open items / unverified

- Apple's own pages for CGRequestListenEventAccess and NSMicrophoneUsageDescription did not render; macOS permission rows are from forum threads and general knowledge.
- GNOME GlobalShortcuts portal status unconfirmed from GNOME sources.
- faster-whisper and sherpa-onnx licenses not stated in READMEs; check LICENSE files.
- Apple Silicon requirement of mlx-whisper not stated on its README; MLX itself targets Apple silicon **[unverified]**.
- No accuracy/speed benchmarks run here; numbers are vendor-reported.
- Windows microphone privacy setting and Linux Flatpak mic portal rows are unverified.
