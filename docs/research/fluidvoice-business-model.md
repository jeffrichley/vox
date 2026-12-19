# How FluidVoice makes money

Ticket: jeffrichley/vox#83 (map #81). Researched 2026-12-18. Sources: first-party only (repo, site, docs, HF org, installed app); third-party review sites ignored. `[unverified]` marks gaps.

## Answer in one paragraph

**As of 2026-12, FluidVoice has no paid product and no feature gate we could find.** The Mac app is free, GPLv3, with no license check in the source or the installed bundle. Visible monetization is (1) GitHub Sponsors (21 current, 50 past sponsors; no tiers), and (2) an "Enterprise" sales funnel (early models, shared dictionary, direct team access; no public price). One component, the **Fluid Intelligence** local-LLM runtime and its model weights, is closed/restricted (personal non-commercial only; commercial licence "by contacting the owner"). That is the real lever. Funding: none disclosed. The company looks like a solo or tiny operation (Altic) using the free app as a funnel for reach, plus the enterprise sale and sponsorships.

## 1. Who is behind it

- Company: **Altic** (altic.dev), "a company that makes on-device software for the Mac"; products: FluidVoice, FluidWrite (soon), MCP (macOS automation), Pilot (A/B testing agent), Glu (soon). No team, founder, funding or pricing on the page. [altic.dev](https://altic.dev/)
- GitHub owner `altic-dev` is a **User account** (not an org), display name "ALTIC", created 2025-08-05, 254 followers, 21 public repos. [GitHub API](https://api.github.com/users/altic-dev)
- Team size: `altic-dev` has 1,115 commits; next contributor 209 (`grohith327`), then 31, 29, 16, 16; 62 contributors total. Inference: one primary developer plus a few part-time contributors. No named founders anywhere first-party. [contributors API](https://api.github.com/repos/altic-dev/FluidVoice/contributors)
- Legal entity: not stated. Site and privacy policy say only "© 2025–2026 FluidVoice"; contact is reachus@fluidvoice.com. [privacy policy](https://www.fluidvoice.com/fluid/privacy-policy), [security](https://www.fluidvoice.com/security)
- Funding: none found (no mention on site, docs, GitHub; searches for funding/Product Hunt/HN surfaced nothing first-party). `[unverified: no funding round found; absence is not proof]`

## 2. License: what is actually open

| Part | License | Source |
|---|---|---|
| Mac app (`altic-dev/FluidVoice`) | **GPLv3 since 2026-02-23**; earlier releases Apache-2.0 | [README License](https://github.com/altic-dev/FluidVoice#license), [FAQ](https://www.fluidvoice.com/fluid/faq) |
| Fluid Speech Pro/Mini weights (HF `FluidVoice-Labs`) | CC BY 4.0 (permits commercial use) | README; HF API tags `license:cc-by-4.0` |
| **Fluid Intelligence / Fluid-1 cleanup model** (HF `altic-dev/FluidIntelligence`) | Gemma Terms + Altic addendum: "licensed only for personal, non-commercial use"; no commercial use, hosting, bundling, fine-tuning without written permission; "Commercial licensing is available by contacting the owner" | [HF model card](https://huggingface.co/altic-dev/FluidIntelligence) |
| **Fluid Intelligence runtime** (`FluidIntelligenceCore`, `FluidDecode` bundles, `fluid-intelligence-mlx` helper) | Not in the public repo: `Package.swift` has no such target; the installed app ships them as prebuilt bundles/helpers. Docs: "Fluid Intelligence is privately maintained so the core dictation experience can remain free for everyone." | local `/Applications/FluidVoice.app/Contents/{Helpers,Resources}`; repo `Package.swift`; [docs intro](https://docs.altic.dev/fluidvoice/introduction) |
| Windows/Linux (`altic-dev/FluidVoice-Desktop`) | **No source**: "The source code will be released later"; repo holds only binaries/issues. No licence stated on the Windows page. | [repo README](https://github.com/altic-dev/FluidVoice-Desktop), [Windows page](https://www.fluidvoice.com/windows) |
| Forks | GPLv3 permits forks (1,055 forks); the site warns of a lookalike `fluidvoice.org` | README warning |
| Altic MCP (agent automation) | Apache-2.0, 179 stars | [repo](https://github.com/altic-dev/altic-mcp) |

Reading: "open source" is true for the shell and the Speech models; the **AI cleanup layer is the proprietary part**. The switch Apache→GPL on 2026-02-23 blocks a competitor from taking the app closed-source (copyleft), while Altic as copyright holder can still relicense/dual-license. `[unverified: whether a CLA exists; CONTRIBUTING.md mentions none, so contributor code may complicate dual-licensing]`

## 3. Pricing, gates, trial mechanics

- Site FAQ: "Is FluidVoice free? Yes. Personal dictation is free, with no subscription." Docs FAQ: "completely free and open source—no subscription, no paid tiers, no feature gating." No pricing page, no trial, no account. [site FAQ](https://www.fluidvoice.com/fluid/faq), [docs FAQ](https://docs.altic.dev/fluidvoice/faq)
- **Gate mechanics: none found.** Grep of the repo for paddle/lemonsqueezy/revenuecat/storekit/license key/subscription/paywall/stripe/polar/gumroad returned nothing relevant (only unrelated "trial" test names). Installed bundle (v1.6.15): Info.plist has only a PostHog key; Frameworks are `CTranscribe`, `llama`, `MediaRemoteAdapter`; updates via mxcl `AppUpdater` (GitHub Releases). No licensing/payment framework. [repo `Package.swift`](https://github.com/altic-dev/FluidVoice/blob/main/Package.swift); local bundle.
- Only server contact in code besides models/updates: `altic.dev/api/fluid/feedback` and `/examples` (feedback/transcription-example reporting, opt-in) and `models.fluidvoice.com` (model CDN). No auth/entitlement endpoint. [source grep]
- The only in-app money surface is a Sponsor link in `FeedbackView.swift`. (No nag found.)
- Naming trap: "Pro-powered transcripts" in FluidMeet = **Fluid Speech Pro model**, not a paid tier.
- Optional cloud: bring-your-own-key (OpenAI, Groq, custom); the user pays the provider, Altic takes nothing. Meetings summaries on-device or via the user's provider. [FAQ](https://www.fluidvoice.com/fluid/faq)

## 4. Revenue paths (what Altic can sell)

1. **GitHub Sponsors**: monthly/one-time custom amounts, no tiers, no goal; 21 current + 50 past sponsors; stated use: "build FluidVoice for every OS… train smaller and better AI models". Revenue plausibly small (no amounts public). [sponsors page](https://github.com/sponsors/altic-dev)
2. **Enterprise**: "Only for Enterprise teams": early access to newest speech/cleanup models, research previews (FluidVoice Labs), **shared company dictionary**, direct access to builders; "Discuss a pilot" via sales; security page invites sharing "device management, configuration enforcement, network restrictions and audit requirements with sales". No price, no SSO/MDM described. FAQ: for managed rollouts "contact FluidVoice to review licensing for the version you plan to deploy". [enterprise](https://www.fluidvoice.com/enterprise), [security](https://www.fluidvoice.com/security)
3. **Commercial licence of Fluid Intelligence** (model non-commercial; "available by contacting the owner"). This also means companies can't legally use the cleanup model at work without a deal. Likely the enterprise hook. `[inference]`
4. **Reach funnel** for the other Altic products (MCP, Pilot, FluidWrite, Glu) and for Windows/Linux/iOS/Android versions. `[inference]`

## 5. Hosted / cloud features

None run by Altic for dictation: speech and cleanup are local; "Models download from our own model server"; feedback/survey/waitlist emails kept by the company; weekly basic activity + default-on detailed analytics (PostHog, EU host; never audio/transcripts), opt-out in Settings. iPhone sends none. [FAQ](https://www.fluidvoice.com/fluid/faq), [privacy](https://www.fluidvoice.com/fluid/privacy-policy), `Info.plist`.

## 6. Traction (public numbers)

- GitHub: **13,676 stars, 1,055 forks**, 190 open issues, repo created 2025-09-21, last push 2026-12-16. [repo API](https://api.github.com/repos/altic-dev/FluidVoice)
- Site claims "345,000+ downloads" and "12,000+ stars". Summed release-asset downloads (68 releases, GitHub API) = **~577k**; v1.6.13 alone 52k, v1.6.14 28k, v1.6.15 19k (3 days), so ~20–50k per release, includes in-app auto-updates via GitHub Releases, so not unique users. Site claim and API sum disagree; treat both as soft. [releases API](https://api.github.com/repos/altic-dev/FluidVoice/releases)
- Release cadence: v1.6.13 (2026-11-13), v1.6.14 (12-09), v1.6.15 (12-16): ~weekly.
- HF model downloads (30-day, small): Speech Pro 2.2k, Mini-gguf 3.5k. Fluid Intelligence repo 410. [HF API]
- Revenue: **no revenue claims anywhere** `[unverified]`.

## 7. Platforms and the agent angle (relevant to vox)

- Mac: GA. iPhone: TestFlight. Windows: beta (binaries, closed). Linux: early beta AppImage. Android: waitlist. [README](https://github.com/altic-dev/FluidVoice#get-fluidvoice)
- FluidVoice already ships agent features: **FluidMeet** local API + bundled `fluidvoice` CLI (`meet list/show/summary/search`) and "integrations" so "Claude Code, Codex, and other local tools" read meeting transcripts and live captions; **Command Mode** (voice → actions on the Mac); **Edit Mode**; Altic MCP separately. All free. So agent integration is not an uncontested edge: FluidVoice gives it away. [README](https://github.com/altic-dev/FluidVoice#fluidvoice-meetings-fluidmeet)

## Implications for vox (flagged as inference)

- The incumbent is free, so a paid vox must beat free on something people pay for: **commercial-use clarity** (FluidVoice's best cleanup model is non-commercial; GPL app at work needs legal review), team features (shared dictionary is their enterprise bait), polish, or hosted convenience.
- A GPL competitor is forkable by anyone including vox; a GPL vox could be forked back. Licence choice is a decision.
- Market evidence of willingness to pay is absent from this source set (nobody pays FluidVoice a visible price); the Wispr Flow side of the market (paid) is a separate ticket.

## Open / unverified

- Sponsor revenue, enterprise price/customers, actual funding.
- Whether a CLA exists; whether Windows/Linux will be open or paid.
- Who the people behind Altic are (no first-party names).
