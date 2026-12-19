# The dictation market beyond FluidVoice

Ticket: jeffrichley/vox#84 (map #81). Researched 2026-12-18 from vendor sites, docs and GitHub READMEs. Vendor claims are marked as such. Pricing changes often; re-verify before relying on it.

## Comparison

| Product | Platforms | STT: local vs cloud | Pricing | Open source | Signature edge | Target user | Agent / CLI / API hooks |
|---|---|---|---|---|---|---|---|
| **FluidVoice** (baseline) | Mac (macOS 15+); iPhone TestFlight beta; Windows beta; Linux early beta; Android in progress [1] | Local-first (Parakeet, Whisper, own Fluid Speech models); optional cloud (OpenAI, Groq, custom) [1] | Free per README [1] | GPL-3.0 since 2026-02-23 (Apache 2.0 before) [1] | Free, local, open source; Command Mode, Edit Mode, FluidMeet meetings [1] | Mac users wanting free/local | `fluidvoice` CLI for meetings/transcripts; local API lets Claude Code/Codex read meeting transcripts [1]. No dictation-control hook found. |
| **Wispr Flow** | Dictation: Mac, Windows, Linux, iPhone, iPad, Android [2] | Cloud only: audio is always sent to Wispr servers; settings control retention and training, not processing [3] (search-summarised from Wispr docs; unverified directly) | Free (weekly word cap, size unstated); Pro $15/mo or $12/mo annual; Growth $23-33/seat; Enterprise custom [2] | No | Polished cross-platform cloud dictation + Notetaker; team/enterprise controls [2] | Individuals and teams, broad | Remote MCP server (OAuth) exposing meeting notes/transcripts/calendar, read-only; not dictations [4]. Pricing page contradicts itself on which plan has MCP [2]. |
| **superwhisper** | Mac, Windows, Linux, iOS, Android [5] | Both: local Whisper (free), Parakeet/Cohere local (Pro), cloud models, BYO API keys [5][6] | Free; Pro $8.49/mo, $84.99/yr, $249.99 lifetime; same features on every plan [6] | No | Modes (per-use-case presets), context awareness, local models, lifetime option [6] | Power users, prosumers | Deep links (`superwhisper://record/start`, `mode?key=`), CLI (history, vocabulary), integrations with Claude Code, OpenCode, Codex, Cursor and others; CLI and agent integrations macOS-only for now [7] |
| **MacWhisper** | Mac (iOS/iPad version mentioned, no detail) [8] | Both: local models; cloud via own API keys; Ollama/LM Studio [8] | Free; Pro EUR 64 one-time, lifetime updates [8] | No | File/meeting transcription (speaker recognition, subtitles, watched folders); dictation is secondary [8] | Transcription-heavy users: podcasters, researchers, note takers | "Control from the CLI"; Zapier/n8n/Make/webhooks/Obsidian/Notion [8] (CLI detail not read) |
| **VoiceInk** | macOS 15+ only [9] | Local only (whisper.cpp, Parakeet via FluidAudio, SenseVoice) [9] | Paid license, free trial; build from source free [9]. Price not on README (unverified). | GPL-3.0; source public, no PRs accepted [9] | One-time-style paid local app; per-app/URL Modes, screen-aware AI, dictionary [9] | Privacy-minded Mac users | None found on README [9] |
| **Handy** | Windows, macOS, Linux [10] | Local only (Whisper, Parakeet V3); optional LLM post-processing [10] | Free [10] | MIT; 43.1k stars [10] | Free, cross-platform, "forkable" local dictation [10] | Hobbyists, developers | Real hooks: `--toggle-transcription`, `--toggle-post-process`, `--cancel`; Linux signals; transcription hook pipes text through an executable (macOS/Linux); Raycast extension. No formal API [10] |
| **Aqua Voice** | Mac, Windows, iPhone, Android [11] | Cloud (own model Avalon); README-level local option not stated [11][12] | Free 2,000 words; Pro $10/mo annual ($12 monthly); Max $19/$24; Business $19/seat (annual) [11] | No | Own STT model (Avalon), Edit Mode, Realtime Mode, Deep Context; developer API [11][12] | Pro writers, developers, teams | Strongest agent surface: remote MCP (OAuth; sessions, transcripts, dictionary, settings; does not run dictation), `aqua` CLI on Mac/Windows/Linux, REST API incl. OpenAI-compatible Avalon routes at $0.39/audio hour; Free tier includes MCP and CLI [11][12] (vendor claims) |
| **Apple Dictation** | macOS, iOS [13] | Setting-dependent: can be on-device; may use Siri servers; on-device cleanup via Apple Intelligence on M3+/12 GB [13] | Free, built in | No | Zero install, system-wide, hold-mic-key flow [13] | Everyone | None documented beyond Voice Control and shortcut [13] |
| **Windows voice typing** | Windows 10/11 [14] | Cloud (Azure Speech) by default; on-device "fluid dictation" only on Copilot+ PCs [14] | Free, built in | No | Win+H, zero install [14] | Everyone | None documented [14] |
| **OpenWhispr** (extra) | Mac, Windows, Linux; mobile app in repo [15] | Both: local (Whisper, Parakeet, Cohere); BYO keys or OpenWhispr Cloud [15] | Free local; Cloud free tier 2,000 words/week; paid plans add unlimited, sync, SSO [15] | MIT [15] | Open-source alternative to Wispr Flow + Granola, cross-platform [15] | Cost-sensitive cross-platform users | Public API and MCP server, listed under paid Cloud plans; no CLI mentioned [15] |
| **Talon** (extra) | macOS, Windows, Linux (X11) [16] | Not stated on site [16] | "Talon+" via Patreon, price not listed [16] | License is a EULA; open-source status not stated [16] | Hands-free voice commands, head/mouse/sound control; `.talon` scripts [16] | Accessibility users, hands-free coders | Scripting via `.talon` files [16] |

## Gaps

1. **Cross-platform + local + dictation-quality, in one product.** Wispr Flow and Aqua are cross-platform but cloud-only (Aqua local not stated). VoiceInk and MacWhisper are Mac-only. Handy is cross-platform and local but unpolished and has no agent surface beyond flags. FluidVoice's Windows/Linux are beta/early beta [1]. superwhisper covers all five platforms with local models, so it is the closest incumbent; its agent integrations are macOS-only [7].
2. **Agent surface is thin and mostly read-side.** Wispr's MCP is read-only over meetings [4]. Aqua's MCP does not run dictation [12]. FluidVoice's CLI reads meetings [1]. superwhisper's CLI reads history and edits vocabulary [7]. Handy's flags are the only true remote control of dictation itself [10]. Nobody found offers agents the full loop: start/stop dictation, get structured output, voice-to-agent-prompt, with permissions. (Absence claim: based on pages read, not an exhaustive search.)
3. **Agent integrations are Mac-only or paid.** superwhisper's CLI/agents are macOS-only [7]; OpenWhispr's MCP/API sit behind paid Cloud plans [15]; Wispr's MCP is in Pro [2]. Aqua gives MCP/CLI free [11], an exception.
4. **Linux is badly served.** Only Wispr, superwhisper, Handy, OpenWhispr, Talon (X11) and FluidVoice early beta list Linux. Wayland support not verified for any.
5. **Pricing split.** Subscriptions ($8-15/mo) vs lifetime/one-time (superwhisper $249.99, MacWhisper EUR 64) vs free OSS (Handy, FluidVoice, OpenWhispr). Free open-source competitors compress willingness to pay for plain dictation; revenue likely needs cloud/team/agent features or a polish/convenience premium. (Inference.)
6. **Built-in dictation is weak at the edges**, but good enough for casual users: Windows voice typing is cloud [14]; Apple's can be on-device but has no automation hooks [13]. (Quality claim is unmeasured here.)

## Open questions for the map

- Accuracy/latency benchmarks were not gathered; every "edge" above is vendor-stated.
- Wayland, and Windows/Linux injection ("type where the cursor is") quality in Handy/OpenWhispr, not tested.
- Real usage/revenue numbers for any competitor not found.
- Wispr's local/cloud claim rests on a search summary of Wispr's docs; confirm on docs.wisprflow.ai.

## Sources

1. FluidVoice README: https://github.com/Altic-Dev/FluidVoice
2. Wispr Flow pricing: https://wisprflow.ai/pricing
3. Wispr Flow data/privacy docs (via search): https://docs.wisprflow.ai/articles/4709791908-understanding-privacy-mode-and-cloud-sync , https://wisprflow.ai/security
4. Wispr Flow MCP docs: https://docs.wisprflow.ai/articles/9551372685-connect-an-mcp-client-to-wispr-flow-remote-mcp-server
5. superwhisper pricing: https://superwhisper.com/pricing
6. superwhisper plans docs: https://superwhisper.com/docs/billing/plans.md
7. superwhisper docs (deep links, CLI, coding agents): https://superwhisper.com/docs/get-started/coding-agents , https://superwhisper.com/docs/modes/switching-modes
8. MacWhisper: https://macwhisper.com/
9. VoiceInk README: https://github.com/Beingpax/VoiceInk
10. Handy README: https://github.com/cjpais/Handy
11. Aqua Voice pricing: https://aquavoice.com/pricing
12. Aqua API/MCP/CLI: https://aquavoice.com/docs/api , https://aquavoice.com/blog/introducing-aqua-api-and-mcp , https://aquavoice.com/blog/introducing-aqua-cli
13. Apple Dictation: https://support.apple.com/guide/mac-help/use-dictation-on-mac-mh40584/mac
14. Windows voice typing: https://support.microsoft.com/en-us/windows/use-voice-typing-to-talk-instead-of-type-on-your-pc-fec94565-c4bd-329d-e59a-af033fa5689f
15. OpenWhispr README: https://github.com/OpenWhispr/openwhispr
16. Talon: https://talonvoice.com/
