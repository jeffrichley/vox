# FluidVoice feature inventory

Ticket: jeffrichley/vox#82 (map #81). Researched 2026-12-18 against FluidVoice **1.6.15 (build 36)**, the latest release (published 2026-12-16).

Source tags: **[repo]** github.com/altic-dev/FluidVoice (GPL-3.0, ~13.7k stars) · **[site]** fluidvoice.com (home, `/faq`, `/enterprise`) · **[rel]** GitHub release notes v1.6.13–1.6.15 · **[local]** the installed app, inspected read-only (Info.plist, bundle listing, `codesign` entitlements, `defaults read`, `~/Library/Application Support`, bundled `fluidvoice` CLI help). Anything marked *(unverified)* I could not confirm from a primary source.

## Bottom line

- **Free, open source (GPLv3 since 2026-02-23; Apache-2.0 before), no paid consumer tier.** "Personal dictation is free, with no subscription" [site /faq]. Revenue paths: GitHub Sponsors and an **Enterprise** tier with no listed price ("Reach out") [site /enterprise, repo README].
- **Mac-first, now multi-platform:** Mac (shipping), Windows (beta), Linux (early beta), iPhone (TestFlight beta), Android (waitlist) [site /faq].
- **Local-first.** On-device speech and cleanup models; cloud LLMs only by bring-your-own key.
- **Agent integration already exists, narrowly:** a bundled read-only CLI plus a Claude Code/Codex skill (`fluidmeet`) and a localhost HTTP API, all about *meetings*. Nothing for driving dictation from an agent, and no MCP server for FluidVoice itself.

## 1. Capture

| Feature | Tier | Source |
|---|---|---|
| Global hotkey, usable from any app; hold (push-to-talk) or toggle modes (`hotkeyMode` hold/toggle in settings code) | Free | [repo README], [repo SettingsStore] |
| Several dictation shortcuts, each with its own cleanup style and optional auto-send after dictating | Free | [rel 1.6.14] |
| Left/right modifier keys distinguished in shortcuts; configurable Cancel Recording shortcut (default Esc) | Free | [rel 1.6.13] |
| Optional "Hold Space to Mute" (pauses recording inside a dictation; off by default) | Free | [repo README] |
| Microphone selection: manual or priority list; app-only mic selection | Free | [local] `MicrophoneSelectionMode`, `MicrophonePriority` |
| Recording start/stop sounds (several cue packs bundled) | Free | [rel 1.6.13], [local] Resources `cue_*.m4a` |
| File transcription: saved audio and voice notes transcribed locally; saved file transcripts browsable, speakers labelled | Free | [repo README], [rel 1.6.14] |
| Optional audio history with budget controls and ZIP export | Free | [repo README] |
| Meeting capture (no bot): mic plus selected app's system audio (needs Screen & System Audio permission) | Free (Apple Silicon only) | [site], [local] Info.plist `NSAudioCaptureUsageDescription` |

## 2. Transcription models (all selectable; all free)

| Model | Languages / notes | Source |
|---|---|---|
| **Fluid Speech Pro / Mini / Pico** (own models; Pro is 0.63B params, weights CC BY 4.0; claimed #1 under-1B on Open ASR Leaderboard at launch) | 25 languages, Apple Silicon | [repo README], [site] |
| Nemotron Speech 3.5 and Nemotron 3.5 Multilingual | ~40 languages | [repo README] |
| Parakeet TDT v3 / v2; Parakeet Flash (beta, live) | v3: 25 langs; v2 and Flash: English | [repo README] |
| Qwen3 ASR 1.7B | 30 languages, auto-detect | [repo README], [rel 1.6.13] |
| Cohere Transcribe (v2 and v2 Nano) | 14 languages, auto-detect; "Fast mode" up to 5x faster via cohere-metal (MIT) | [rel 1.6.14, 1.6.15] |
| Apple Speech | per macOS; language/region choice on macOS 26+ | [repo README], [rel 1.6.13] |
| Whisper Tiny–Large | up to 99 languages; **the only option on Intel Macs** | [repo README], [site] |

Local state: installed copy has `SelectedSpeechModel = fluid-parakeet-pro` and downloaded `fluid-parakeet-pro-coreml`, `parakeet-eou-streaming`, `parakeet-tdt-0.6b-v2-coreml` under `~/Library/Application Support/FluidAudio/Models` [local]. Models are fetched from `models.fluidvoice.app` (signed feed, `speech-model-feed.json` with signature + SHA-256s) and Hugging Face `altic-dev/FluidIntelligence` [local].

Runtime stack (bundle): `CTranscribe.framework`, `llama.framework`, `MediaRemoteAdapter.framework`, MLX helper `fluid-intelligence-mlx`, CoreML `FluidSpeechProPreprocessor.mlmodelc`, Metal `default.metallib` [local]. Linux/Windows use `parakeet.cpp` runtimes (CPU/Vulkan/CUDA) [FluidVoice-Desktop releases].

## 3. Text delivery

- Text typed/pasted at the cursor in any app via Accessibility APIs ("Smart Typing") [repo README].
- Two insertion modes: `reliablePaste` (installed default) and `standard` [repo SettingsStore, local `TextInsertionMode`]. Clipboard is preserved; undelivered text stays on the clipboard for manual recovery [rel 1.6.13, 1.6.15].
- "Insert Last" re-inserts the previous transcription [rel 1.6.15].
- Per-app delivery handling for Electron/browser editors (text-field detection, retry/recovery) [rel 1.6.13, 1.6.15].
- Auto-send (press Enter-equivalent) per shortcut [rel 1.6.14].
- All free.

## 4. Post-processing / AI

- **Fluid Intelligence** (local cleanup LLMs, Apple Silicon only, "research previews", no account or key): *Fluid 1.1 Ripple* (~600 MB, faster) and *Fluid 1.1 Splash* (~750 MB, more accurate); strips fillers/false starts, formats lists, email writing with sign-off, spoken quantities/currency, named emoji, code/filenames preserved. Optional screen-context ("Read my screen", off by default). Free [site, rel 1.6.13/1.6.14]. Installed: Splash, ~3.5 GB `fluid-1-nvfp4-mlx` artifacts referenced, Gemma-4-based per bundle manifest [local `FluidIntelligenceMLXArtifacts.json`].
- **Cleanup styles**: per-app / per-website strength and tone; seeded defaults for Mail, Messages, Discord, Teams, Zoom and sites such as Slack, Gmail, GitHub, Linear, Notion [local `CleanupModeSeededApps/Websites`; rel 1.6.14]. Free.
- **Cloud enhancement, bring your own key**: OpenAI, Groq, custom OpenAI-style providers; keys in macOS Keychain. Free app, provider bills you [repo README, site /faq].
- **Edit Mode (beta)**: voice-rewrite/write in any text box using local "Edit 1.1" model or your own provider [repo README, rel 1.6.13].
- **Custom dictionary**: names/jargon, instant replacements, experimental pronunciation training, auto-suggested corrections with local audio saved for training; import/export [repo README, rel 1.6.13]. Free. Enterprise adds a *shared company dictionary* [site /enterprise].
- Local-model dictionary boost for Parakeet (`parakeet_custom_vocabulary.default.json`) [local].

## 5. Commands

- **Command Mode**: speak a request; an LLM agent runs it via an `execute_terminal_command` tool (shell on your Mac), with confirmation for destructive commands (rm/mv-style prefixes and patterns), can see screen and attached images; works with OpenAI/Groq/custom providers, or Apple Intelligence on macOS 27+ [repo `CommandModeService.swift`, rel 1.6.13/1.6.14, site]. Free (BYO key or local).
- Launch apps, run Shortcuts, trigger system actions [repo README].
- Chat sessions persisted (`CommandModeChatSessions`) [local].

## 6. Meetings (FluidMeet / "FluidVoice Meetings")

Apple Silicon, macOS 15+, all free [repo README, site].
- Bot-free recording of online (Zoom, Meet, Teams, Helium detected) or in-person meetings; start/end prompts with cancellable countdown; auto-stop on call end.
- Local transcription (Fluid Speech Pro with Parakeet fallback) and local diarization (installed: `nemotron-3-diarization` CoreML) [rel 1.6.13, local].
- Live captions (floating window) with speaker labels; pin/rename speakers; user notes; audio playback; transcript editing; re-transcribe in another language from saved audio.
- Calendar-aware naming and attendee suggestions (EventKit) [local `NSCalendarsFullAccessUsageDescription`, rel 1.6.14].
- Summaries local or via chosen cloud provider; multiple styles; marked outdated when transcript changes [skill text, rel].
- Export Markdown / text / JSON. Audio retention policy (`MeetingAudioRetentionPolicy = days7` locally).

## 7. Integrations and agent hooks (relevant to vox's thesis)

1. **Bundled CLI** `Contents/Helpers/fluidvoice` (symlink `fv-serve`; source `Sources/FluidVoiceCLI/main.swift`). **Read-only, meetings only**: `meet list|show|summary|search`, `status`, `skill` (prints the skill file), `--json` [local `--help`, repo]. Optional link into `~/.local/bin` [repo README].
2. **`fluidmeet` skill** (the one in `~/.claude/skills/fluidmeet/SKILL.md`): *installed by FluidVoice itself*, header comment "Installed by FluidVoice. Remove it in FluidVoice: FluidMeet settings > Integrations." Installer supports **Claude Code** (`~/.claude/skills`) and **Codex** (`~/.codex/skills`); other agents get copy-paste instructions to the clipboard [local, repo `FluidServeSkillInstaller.swift`, `MeetingAgentIntegrations.swift`]. Meeting sharing is gated by a user toggle (`FluidServeMeetingAccessEnabled`), the skill tells agents never to bypass it, and to treat transcripts as data not instructions [local].
3. **Local HTTP API** (Hummingbird server, `127.0.0.1` and `::1`, default port **47733**, **off unless `LocalAPIEnabled`**; Host/Origin checks vs browser access): `GET /v1/health`, `/v1/history`, `/v1/meetings`, `/v1/meetings/transcript`, `/v1/meetings/live`; dictionary `GET/POST /v1/dictionary/replacements` and `/custom-words`; `POST /v1/transcribe`, `POST /v1/audio/transcriptions` (OpenAI-compatible, added 1.6.15), `POST /v1/postprocess` [repo `LocalAPIRouter.swift`, rel 1.6.13/1.6.15]. Entitlement `network.server` matches [local]. Not documented on the website (*public docs unverified*).
4. **No MCP server for FluidVoice.** The site footer links "Altic MCP" (`altic.dev/mcp`), a separate Apache-2.0 server with 64 Mac-control tools for Claude; the page does not state a relationship to FluidVoice [site, altic.dev/mcp].
5. Cloud AI providers (OpenAI, Groq, custom) [repo README].

## 8. Settings and app shell

Menu-bar item, main window with dashboard (today's usage, recommended models, recent meetings), global search across dictations/meetings/dictionary/styles/settings, accent colour, light/dark, notch-aware overlay (several sizes, live preview), launch at startup, auto-update with beta channel, backup/restore of settings, Debug logs toggle, onboarding with playground [repo README, rel, local]. Default-on anonymous analytics (PostHog EU host, anonymous install ID; no audio/text/prompts) can be switched off [site, repo README, local Info.plist]. All free.

## 9. Platform support

| Platform | Status | Source |
|---|---|---|
| macOS 15+ | Shipping. Apple Silicon for Fluid Speech, Fluid Intelligence, Meetings; Intel = Whisper only | [site /faq], [local `LSMinimumSystemVersion 15.0`] |
| Windows | Beta (releases on altic-dev/FluidVoice) | [site], [FluidVoice-Desktop README] |
| Linux | Early beta, AppImage, signed self-update; closed source for now | [FluidVoice-Desktop README] |
| iPhone | TestFlight beta, no analytics | [site /faq] |
| Android | Waitlist | [site /faq] |

Windows/Linux feature parity is not documented ("Other platforms have their own model availability") [site /faq].

## 10. Free vs paid summary

- **Everything above is free** on the personal Mac app. No licence key or paywall found in README, site, FAQ or local prefs (no entitlement/licence keys in `defaults`).
- **Enterprise (paid, no public price):** early access to new speech/cleanup models, FluidVoice Labs research previews, shared company dictionary, direct team access for rollout, vocabulary and integrations; speech-model tuning to company vocabulary [site /enterprise, /].
- **Costs outside the app:** cloud LLM providers billed to the user; GitHub Sponsors donations [repo README].

## 11. Local install facts (read-only inspection)

- Bundle: Info.plist 1.6.15 / build 36, min macOS 15.0, Xcode 27.2 toolchain, bundle id `com.FluidApp.app`, category productivity, `LSUIElement=false`.
- Usage-description permissions: Accessibility, Microphone, Screen & System Audio, Calendars (full), Speech Recognition, Apple Events (login items).
- Entitlements (`codesign -d --entitlements -`): audio-input, camera, bluetooth, usb, addressbook, calendars, location, print, apple-events (System Events), `network.client` **and** `network.server`, downloads and user-selected files read-write, `cs.disable-library-validation`. Not sandboxed per this list (no `app-sandbox` key) *(inferred)*.
- Support dirs: `FluidVoice/` (Meetings, MeetingModels, `TranscriptionHistory.sqlite3` with one `history` table, speech-model feed), `FluidAudio/Models`, `FluidIntelligence/Models`, `Fluid/RollbackBackups`, `com.FluidApp.app/Analytics`.
- Defaults inspected; secret-bearing values redacted (hotkey, token limits and the analytics install ID and PostHog key are not reproduced here).

## Open questions

- Local API docs/auth: no token seen; protection is loopback bind plus Host/Origin checks. Is there a documented contract? (unverified)
- Windows/Linux feature parity vs Mac.
- Enterprise price and what "tuning" means in practice.
- Whether dictation itself (not just meetings) is exposed to agents; the API has `/v1/transcribe` and `/v1/postprocess`, but no CLI or skill for it.
