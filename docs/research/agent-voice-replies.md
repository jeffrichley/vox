# Agent voice replies and full-duplex voice today

Ticket: jeffrichley/vox#95 (map #81). Researched 2026-12-18. Sources are primary (vendor docs, repos, licenses, HF model cards); anything not verified at the source is marked **[unverified]**. Terms per GLOSSARY.md (on branch `docs/glossary`): **Voice reply**, **Conversation**, **Barge-in**. Dictation/STT competitors are out of scope (#84, #85, #86).

## TL;DR

- **No dictation app speaks agent replies.** Superwhisper's agent plugins are one-way (voice in; done-notification text, not spoken). FluidVoice and Aqua Voice show no TTS. Voice replies live in harness vendors' cloud products (Codex/ChatGPT Voice, Cursor voice chat) and in a few open MCP/hook hacks. Open, local, cross-platform **Voice reply** is unoccupied.
- **The closest open competitor is VoiceMode** (MIT, MCP + Claude Code plugin; Whisper.cpp + Kokoro local; Linux/macOS/Windows). It has **no Barge-in** (a user-written patch is an open issue).
- **Local TTS is solved at the CPU level**, but licenses split the field: Kokoro-82M (Apache-2.0 weights) and Pocket TTS (MIT code, CC-BY-4.0 weights, ~200 ms first chunk on CPU) are clean; Piper's maintained engine is **GPL-3.0**; Chatterbox and Supertonic are **archived**.
- **Barge-in's hard part is echo, not VAD.** Silero VAD (MIT) correctly flags the agent's own voice as speech; platform AEC exists on all three OSes but each is a different API. Headphones sidestep it.
- **Frameworks (Pipecat, LiveKit Agents) can run locally but are Python pipeline frameworks, not embeddable engines.** Pipecat is BSD-2 and the better fit. LiveKit's turn model is license-locked to LiveKit Agents. TEN VAD has a competing-use clause.

## 1. Who speaks replies today

| Product | Speaks replies? | How | Local? | Source |
|---|---|---|---|---|
| **Claude Code** | **No built-in TTS.** `/voice` is dictation only. The **Stop hook** receives `last_assistant_message`, and the docs name "read-aloud or notification hooks" as the intended use, so a DIY voice reply is a 5-line hook | Cloud STT (audio to Anthropic); hooks are local shell | Hook: yes | [voice-dictation](https://code.claude.com/docs/en/voice-dictation.md), [hooks](https://code.claude.com/docs/en/hooks.md) (Stop section) |
| **Codex (ChatGPT Voice)** | Yes (implied: "choose a voice"). Live conversation about tasks; starts/checks tasks; reports progress/blockers while work continues; **"You can interrupt ChatGPT during a response"** (Barge-in). Desktop app, Codex on iOS via paired host; paid plans; rollout-gated | Cloud | No | [learn.chatgpt.com/codex/features/voice](https://learn.chatgpt.com/codex/features/voice) |
| **Cursor voice chat** | Yes, realtime speech-to-speech, agent speaks progress notes (from #85 research; page partly unverified) | Cloud, signed-in | No | [changelog](https://www.cursor.com/changelog/voice-chat) |
| **Superwhisper** | **No.** Agent plugins (Claude Code, OpenCode, Codex, Cursor, Pi, Grok, DeepSeek): voice answers, done-notification showing the final message (not stated as spoken), voice approve/deny. macOS only | Local app | Yes | [coding-agents](https://superwhisper.com/docs/get-started/coding-agents.md) |
| **FluidVoice** | No TTS or read-aloud in README (grep of README) | Local | n/a | [README](https://github.com/altic-dev/FluidVoice) |
| **Aqua Voice** | No evidence of TTS or agent replies; marketed as dictation **[unverified: only the use-cases page surfaced]** | Cloud | n/a | [use-cases](https://aquavoice.com/use-cases) |
| **VoiceMode** (`mbailey/voicemode`, MIT, 1.5k stars, active Dec 2026) | **Yes.** "Natural voice conversations with Claude Code (and other MCP capable agents)". `/voicemode:converse` MCP tool speaks then listens; Whisper.cpp STT + Kokoro TTS local, OpenAI API as fallback; silence detection; Linux, macOS, Windows (native or WSL); Python 3.10-3.14; needs PortAudio/ffmpeg | Fully local option | Yes | [README](https://github.com/mbailey/voicemode) |

VoiceMode gaps: its converse loop is turn-based (speak, then listen). Barge-in is not built in: [issue #585](https://github.com/mbailey/voicemode/issues/585) is a user's local patch (separate trigger process, Silero VAD plus a volume gate) offered as a PR, **open, not merged**. Its own measurements (n=1, WSL2, laptop speakers): Silero alone gave 8 false triggers in 20 s of echo-only audio; a -35 dBFS volume gate plus a 192 ms minimum removed them; without a pre-roll handoff, only 1 of 4 words after the cut were kept. A maintainer-side successor, "Session Kit", is announced in the README (macOS, preliminary Linux).

Pattern: Voice replies exist as (a) closed cloud realtime features inside a vendor's own harness, or (b) glue (hook or MCP tool + TTS). Nothing is harness-agnostic, local, **and** supports Barge-in.

## 2. Local TTS engines

| Engine | Code license | Weights license | Size / hardware | Latency / notes | Status | Source |
|---|---|---|---|---|---|---|
| **Kokoro-82M** | Apache-2.0 (`hexgrad/kokoro`) | **Apache-2.0** | 82M params; CPU or GPU; ONNX port `thewh1teagle/kokoro-onnx` (MIT) ~300 MB, ~80 MB quantized, "near real-time on macOS M1" | Multi-language (en US/UK, es, fr, hi, it, ja, pt-br, zh); uses `misaki` G2P and **espeak-ng** for out-of-dictionary fallback (espeak-ng is GPL **[unverified]**, check redistribution) | `kokoro` repo last pushed Aug 2025 (stable); `kokoro-onnx` active Dec 2026 | [kokoro](https://github.com/hexgrad/kokoro), [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx), [HF card](https://huggingface.co/hexgrad/Kokoro-82M) |
| **Pocket TTS** (Kyutai) | MIT | **CC-BY-4.0** (attribution); per-voice licenses listed on [kyutai/tts-voices](https://huggingface.co/kyutai/tts-voices) | 100M params (also 18M/7M/1.9M English variants); **CPU only, 2 cores**, PyTorch 2.5+ | **~200 ms to first audio chunk, ~6x real-time on MacBook Air M4**, streaming, infinite-length input, voice cloning; en/fr/de/pt/it/es/nl | Very active (Dec 2026) | [repo](https://github.com/kyutai-labs/pocket-tts), [HF](https://huggingface.co/kyutai/pocket-tts) |
| **Piper** | **GPL-3.0-or-later** (`OHF-Voice/piper1-gpl`, v1.9.2, Dec 2026; embeds espeak-ng). Old MIT repo `rhasspy/piper` is **archived** ("Development has moved") | Per-voice, set by each voice's training data; project makes no grant | Small ONNX voices, CPU; `pip install piper-tts`; C/C++ API `libpiper` | "Fast and local"; many languages; used by Home Assistant, NVDA | Active; looking for maintainers | [repo](https://github.com/OHF-Voice/piper1-gpl), [LICENSING.md](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/LICENSING.md) |
| **Chatterbox** (Resemble) | MIT | MIT (Turbo HF card: MIT) | Turbo 350M, Nano 110M ("3x realtime on 8 CPU cores"), Multilingual 500M | Paralinguistic tags | **Retired Aug 2026, unmaintained** | [README](https://github.com/resemble-ai/chatterbox) |
| **Supertonic** | MIT | per its repo license | 99M, ONNX Runtime, 31 languages | "Real-time" claim, no figures read | **Archived** (moved to `supertone-oss-archive`) | [README](https://github.com/supertone-inc/supertonic) |
| **sherpa-onnx** (k2-fsa, Apache-2.0) | Apache-2.0 | n/a (hosts several models) | One C++ runtime for **TTS + ASR + VAD** on Windows, macOS, Linux, Android, iOS; many language bindings | Not a model; a cross-platform host that could run Kokoro/Piper-class models plus Silero/TEN VAD | Very active | [README](https://github.com/k2-fsa/sherpa-onnx) |
| **OS-native** (macOS `say`/AVSpeechSynthesizer, Windows SAPI/OneCore, Linux speech-dispatcher/espeak) | OS | n/a | Zero download | Robotic quality, zero extra footprint, usable as instant fallback **[unverified: not re-checked against Apple/Microsoft docs]** | n/a | n/a |

Not covered (note for follow-ups): Orpheus-TTS (Apache-2.0, last push Dec 2025), Sesame CSM (Apache-2.0, last push May 2025), Kyutai TTS (delayed-streams-modeling, Apache-2.0, GPU-oriented), F5-TTS, Dia. Quality is subjective and **no listening test was done**; latency numbers above are vendor claims.

Implications for vox:
- Default candidates: **Kokoro (ONNX)** for license cleanliness and a small download; **Pocket TTS** for streaming first-chunk latency (but CC-BY weights need attribution, and it pulls PyTorch). Piper's GPL engine is a licensing problem if vox ships it linked into an MIT binary; shelling out to a user-installed `piper` is a softer boundary **[legal reading is Jeff's call, not verified]**.
- Streaming matters for Barge-in: a TTS that emits chunks early lets the player stop within one chunk. Pocket TTS documents streaming; Kokoro's pipeline yields per-sentence chunks (from the README example loop).

## 3. Building blocks of full duplex

### 3.1 VAD

| VAD | License | Notes | Source |
|---|---|---|---|
| **Silero VAD** | **MIT**, "no telemetry, no keys, no expiration" | 8 and 16 kHz, 30+ ms chunk in **<1 ms on one CPU thread**; PyTorch or ONNX; trained on 6000+ languages | [README](https://github.com/snakers4/silero-vad) |
| **TEN VAD** | **Apache-2.0 plus extra conditions**: may not be deployed "in a way that competes with Agora's offerings" or that "allows others to compete"; solely for your Application and its direct End Users (GitHub reports `NOASSERTION`) | Prebuilt libs for Linux/macOS/Windows/Android/iOS/WASM; integrated in sherpa-onnx | [LICENSE](https://github.com/TEN-framework/ten-vad/blob/main/LICENSE) |
| WebRTC VAD | BSD-style **[unverified]** | Used by RealtimeSTT alongside Silero | [RealtimeSTT](https://github.com/KoljaB/RealtimeSTT) |

Silero is the safe default. The TEN clause is a red flag for an open "voice layer" that others will build on.

### 3.2 Echo cancellation (vox must not hear its own Voice reply)

| OS | Mechanism | Constraint | Source |
|---|---|---|---|
| **macOS** | `AVAudioIONode.setVoiceProcessingEnabled(_:)` ("Enables or disables voice processing on the I/O node"), available macOS 10.10+ (AVAudioIONode class availability). Apple forum answer: enabling it **ducks other audio**, with a config property for ducking level | Native Swift/ObjC (or AudioUnit VoiceProcessingIO); not reachable from PortAudio. Ducking would also quiet the user's other audio **[from search summary of forum + WWDC23 notes]** | [AVAudioIONode](https://developer.apple.com/documentation/avfaudio/avaudioionode), [forum](https://developer.apple.com/forums/thread/829753), [WWDC23 10235 notes](https://wwdcnotes.com/notes/wwdc23/10235) |
| **Windows** | Communications stream category lets the OS apply AEC; `IAcousticEchoCancellationControl` lets the app pick the render endpoint used as the reference. **Minimum client Windows build 22621 (Win11 22H2)**; `GetService` returns `E_NOINTERFACE` if the endpoint's AEC doesn't allow control. Older Windows 10 AEC could fail with USB/Bluetooth playback | API is endpoint/driver dependent; needs WASAPI-level code | [IAcousticEchoCancellationControl](https://learn.microsoft.com/en-us/windows/win32/api/audioclient/nn-audioclient-iacousticechocancellationcontrol), search results on [AEC APO model](https://learn.microsoft.com/en-gb/windows-hardware/drivers/audio/windows-11-apis-for-audio-processing-objects) |
| **Linux** | **PipeWire `libpipewire-module-echo-cancel`**: creates virtual `echo-cancel-capture`/`echo-cancel-playback` nodes; default engine `aec/libspa-aec-webrtc` (the only one listed). User-level config in `~/.config/pipewire/pipewire.conf.d/` | Requires PipeWire and the user (or vox installer) to load the module. PulseAudio has a similar module **[unverified]** | [PipeWire docs](https://docs.pipewire.org/page_module_echo_cancel.html) |
| **Portable software AEC** | WebRTC audio-processing (AEC3) and SpeexDSP are the standard libraries **[unverified: freedesktop GitLab mirror blocked fetch; not re-verified at source]**. Pipecat's docs list RNNoise/Krisp/ai-coustics **noise** filters, and the fetched page says nothing on echo | Needs the exact playback reference signal and tight timing alignment, which vox owns since it plays the TTS | n/a |

Practical reading: because vox itself plays the Voice reply, it knows the reference signal. A portable, in-process AEC (WebRTC AEC3 or Speex) fed with vox's own playback is cross-platform but is native-code work and timing-sensitive. OS AEC is better-tuned but three separate integrations. **Headphones make AEC unnecessary** and are the cheap v1 answer. A third option is VoiceMode-patch style: gate on mic level while speaking, which is crude (evidence above: Silero alone false-triggered 8 times in 20 s of echo).

### 3.3 Turn-taking / end-of-turn

- **Pipecat Smart Turn v3.2**: BSD-2-Clause, open weights, training data and scripts; audio-native (PCM, uses prosody, not text); 23 languages; **8 MB int8 CPU build**, 32 MB fp32 GPU build; "as little as 10 ms on some CPUs", <100 ms on most cloud instances; runs only during silence after VAD ([README](https://github.com/pipecat-ai/smart-turn)).
- **LiveKit turn detector**: transformer model under the **LiveKit Model License**, which says the models can be used "only together with the LiveKit Agents framework", **not standalone or with any other framework** ([MODEL_LICENSE](https://github.com/livekit/agents/blob/main/MODEL_LICENSE)). Not usable in vox.
- Pipecat defaults: interruptions on; user-turn **start** strategies are VAD, a transcription fallback, or minimum word count; **stop** strategies are Smart Turn (default), silence timeout, or LLM/classifier completeness ([docs](https://docs.pipecat.ai/guides/learn/speech-input)).
- For dictation-style vox (long pauses are normal while thinking) vs. conversation, the stop-of-turn policy likely differs; Smart Turn is the only open, reusable model found.

### 3.4 Barge-in mechanics (from the sources)

1. Keep VAD on the mic while the Voice reply plays (needs echo suppression, 3.2).
2. On sustained speech, **stop playback and cancel TTS/LLM work** (Pipecat: "When a user turn starts, the bot stops speaking, in-flight work is cancelled").
3. **Don't lose the first words**: keep a rolling pre-roll buffer and hand it to STT (VoiceMode #585: without it, 1 of 4 counted words survived; with a 1 s lookback, 10 of 10).
4. Track what was actually spoken before the cut so the agent's context reflects it **[not found in any source read; design point]**.

## 4. Open frameworks

| Framework | License | Runs fully local? | Fit for vox | Source |
|---|---|---|---|---|
| **Pipecat** | **BSD-2-Clause** | **Yes.** "Run Pipecat on your local machine"; **Local** transport; Whisper/Moonshine/FunASR STT, **Kokoro and Piper** TTS, **Ollama** LLM; Silero VAD; Smart Turn; interruptions default on. Python 3.11-3.14, onnxruntime wheels required. Some `local` extras need system deps | A pipeline framework with frame-based interruption semantics worth copying. Heavy to embed as vox's Engine (Python, many services), but its Silero + Smart Turn + interruption design is portable. Echo not documented on the page read | [README](https://github.com/pipecat-ai/pipecat), [docs](https://docs.pipecat.ai/guides/learn/speech-input) |
| **LiveKit Agents** | Apache-2.0 (framework); **turn models under LiveKit Model License** | Self-hostable ("run the entire stack on your own servers, including LiveKit server"); terminal mode does local audio I/O for testing; designed around WebRTC rooms | Server-shaped (rooms, AgentServer). Poor fit for a desktop local tool; model license blocks reuse | [README](https://github.com/livekit/agents), [MODEL_LICENSE](https://github.com/livekit/agents/blob/main/MODEL_LICENSE) |
| **Kyutai Unmute** | MIT | Self-hosted, but **needs NVIDIA GPU with 16 GB VRAM, x86_64, Linux or WSL; native Windows and Mac not supported** | Wrong platform story | [README](https://github.com/kyutai-labs/unmute) |
| **RealtimeSTT** | Apache-2.0 | Local STT with WebRTC/Silero VAD, wake words; Linux/macOS/Windows | STT side only; no TTS/duplex | [README](https://github.com/KoljaB/RealtimeSTT) |
| **TEN framework** | `NOASSERTION` (custom) | Not examined | Agora-affiliated; check license before any use | [repo](https://github.com/TEN-framework/ten-framework) |
| **OpenAI Realtime / GPT-Live** | API | **No** (cloud speech-to-speech) | Not local; from #85 | [guide](https://developers.openai.com/api/docs/guides/voice-agents.md) |

## 5. Decision-relevant findings

1. **Open space.** Local, cross-platform, harness-agnostic Voice reply with Barge-in does not exist; VoiceMode is the incumbent for replies and lacks Barge-in. Closed vendors (Codex/ChatGPT Voice, Cursor) have it in the cloud.
2. **A Voice reply is cheap to start.** Claude Code's Stop hook already hands over `last_assistant_message` for "read-aloud" hooks; an Engine-backed `vox speak` plus a hook/MCP tool is a small first step before full duplex.
3. **TTS default: Kokoro (Apache-2.0 weights, ONNX) or Pocket TTS (~200 ms first chunk, CC-BY weights).** Avoid linking Piper (GPL-3.0 engine). Chatterbox and Supertonic are archived.
4. **Echo is the gate for Barge-in.** Ship headphones-first or push-to-talk-interrupt as v1; true speaker full duplex needs per-OS AEC (AVAudioIONode voice processing; Windows 22621+ AEC; PipeWire echo-cancel) or in-process WebRTC AEC fed by vox's own playback.
5. **Reusable parts with clean licenses:** Silero VAD (MIT), Smart Turn v3.2 (BSD-2, 8 MB CPU), sherpa-onnx (Apache-2.0, one runtime for TTS+VAD+ASR on all three OSes). Do not use TEN VAD (competing-use clause) or LiveKit's turn models (framework-locked). Pipecat (BSD-2) is the design reference, not the engine.

## Open questions for the map

- Is the v1 Conversation headphones-only (no AEC) with Barge-in by VAD, or must it work on laptop speakers?
- Is Python acceptable for the TTS/duplex layer, or does the Engine need a native/ONNX-only runtime (sherpa-onnx) to keep installs small?
- Attribution tolerance for CC-BY weights (Pocket TTS) versus Apache-only (Kokoro)?
