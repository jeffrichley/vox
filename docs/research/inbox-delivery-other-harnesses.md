# Inbox delivery outside Claude Code

Ticket: jeffrichley/vox#102 (map #81; relies on #93). Researched 2026-12-19. Terms per GLOSSARY.md (on branch `docs/glossary`): **Inbox**, **Question**, **Daemon**, **Surface**.

Evidence labels: **[documented]** vendor docs or release notes; **[source]** read in source code; **[tested]** run on this machine; **[weak]** forum or issue (none used); **[unverified]**. Versions: Codex 0.179.0 (tag `rust-v0.179.0`, commit `def35dc`), OpenCode v2.6.5 (commit `224ee6e`), Copilot CLI 1.0.129, Cursor: docs only, no version (see below). Nothing was tested end to end: no harness could run a model without sign-in.

## Short answer

- **The waiting call alone works nowhere "for free".** Every harness can run `vox inbox --wait`, but a wait blocks the agent's turn, or it runs as a background command the agent must poll. Only OpenCode and Copilot CLI wake the agent when a background command ends.
- **Every harness except Cursor has a documented way to push**, so the v1 spec can offer a per-harness shim like Claude Code's, not only the waiting call. The shims are: `codex queue` (Codex), `POST /api/session/:id/synthetic` (OpenCode), an extension calling `session.send` (Copilot, experimental). Each needs the Daemon to know the agent's session ID.
- **Cursor is unclear.** Its docs moved to `docs.grok.com/build` (Cursor is now "Grok Build"), and several answers are missing.
- Decision for the spec: claim **OpenCode** and **Codex** with the waiting call plus a named limit; call **Copilot CLI** and **Cursor** "preview" until tested.

| Harness | Waiting call (`vox inbox --wait`) | Push into a session | Verdict |
|---|---|---|---|
| **Codex CLI** 0.179.0 | MCP call: cut at 300 s by default (docs say 60, see below). Shell: returns after 30 s at most; agent must poll; no wake on exit found | `codex queue --thread <id> --message` (stable): starts a turn when idle, waits for the turn end when busy. Mid-turn: app-server `turn/steer` | **Works with limits** |
| **OpenCode** v2.6.5 | MCP call: 12 h default. Shell: 2 min foreground, then moves to background and **wakes the session on exit** | `POST /api/session/:id/synthetic`: wakes idle, steers mid-work. Plugin API `ctx.session.synthetic` | **Works** (v2 only) |
| **Copilot CLI** 1.0.129 | MCP call: 180 s default. Shell `mode: "async"` or `detach`: **wakes the agent on exit** | Extension `session.send` (`mode: "immediate"` or `"enqueue"`): **experimental**. Hooks can't push from outside | **Works with limits** |
| **Cursor** (editor and CLI) | TUI MCP call: 6000 s default. Editor: not documented. Background command wake: not documented | None documented. TUI "monitor" turns script output lines into notifications; idle behaviour not documented | **Unknown** |

## Codex CLI

Version 0.179.0, released 2026-12-17. Docs are at `learn.chatgpt.com/docs` (old `developers.openai.com/codex` links point there).

**1. Time limits**
- MCP call. Source sets 300 s per call and 30 s startup ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/codex-mcp/src/rmcp_client.rs#L127-L128) **[source]**). The config reference says `tool_timeout_sec` defaults to 60 and `startup_timeout_sec` to 10 ([docs](https://learn.chatgpt.com/docs/config-file/config-reference.md) **[documented]**). They disagree; the source is newer. Either way the user sets it per server in `config.toml` (`tool_timeout_sec`), not the model. The error text is `timed out awaiting <label> after <duration>` ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/rmcp-client/src/rmcp_client.rs#L410) **[source]**).
- Shell. The default `exec_command` runs in a terminal and returns after `yield_time_ms` (the model chooses it; clamped to 0.25 to 30 s), with a session ID if the command is still running ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/core/src/unified_exec/mod.rs#L70-L75) **[source]**). The command keeps running. A one-shot variant has `timeout_ms`, default 10 s, and kills the command ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/core/src/tools/handlers/unified_exec/exec_command.rs#L358-L379) **[source]**). I did not find which variant a default install uses.
- Empty polls of a background terminal wait 5 s to 300 s (`background_terminal_max_timeout`, default 300000 ms) ([docs](https://learn.chatgpt.com/docs/config-file/config-sample.md) **[documented]**).

**2. Keeping working while a call waits**
- A blocking MCP call holds the turn. Subagents exist ([docs](https://learn.chatgpt.com/docs/agent-configuration/subagents.md) **[documented]**), so another agent could wait; not tested.
- A background terminal lets the agent work on, but it must poll with `write_stdin`. I searched the source for a wake or notice when a background terminal exits and found none; the output events only stream to the UI ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/core/src/unified_exec/async_watcher.rs) **[source]**, negative result, **[unverified]** as a claim of absence). Idle session: nothing wakes it.

**3. Push**
- **`codex queue --thread <UUID or name> --message "..."`**, listed `stable`. Text only. `--resume` also resumes an unloaded session ([docs](https://learn.chatgpt.com/docs/developer-commands.md?surface=cli) **[documented]**). In source it enqueues, then starts a turn only when the thread is idle ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/ext/queue/src/service.rs#L511) **[source]**). Mid-work it waits for the turn to end. `codex queue --help` exists in 0.179.0 **[tested]**.
- It needs the shared background server: the interactive CLI uses it by default (`daemon_auto_start` is on, stage Stable) ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/features/src/lib.rs#L1298-L1304) **[source]**); `--no-daemon` breaks it ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/tui/src/session_queue_commands.rs) **[source]**).
- The thread ID reaches shell commands as `CODEX_THREAD_ID` ([source](https://github.com/openai/codex/blob/def35dc/codex-rs/core/src/exec_env.rs#L30) **[source]**), so `vox agent register` can read it.
- Mid-turn: the app-server has `turn/steer` ("append user input to the active in-flight turn"), `turn/start`, and `thread/inject_items`. A client connects with `codex app-server --listen` and the TUI with `--remote` ([docs](https://learn.chatgpt.com/docs/app-server.md) **[documented]**). Not tested whether a second client may steer a session another client started.
- Hooks: `async: true` command hooks deliver `additionalContext` to the next model request in an active turn. When no turn is active it waits for the next user turn and **does not start one** ([docs](https://learn.chatgpt.com/docs/hooks.md) **[documented]**). A synchronous `Stop` hook may answer `{"decision":"block","reason":...}`, which starts a new turn with `reason` as the prompt; hook timeout defaults to 600 s ([docs](https://learn.chatgpt.com/docs/hooks.md) **[documented]**). So a `Stop` hook that waits for the Inbox could wake an idle session for up to 10 minutes per arming. Not tested. Hooks need trust review once (`/hooks`).

**4. Verdict: works with limits.** The wait works as an MCP tool if the user raises `tool_timeout_sec` or the wait is capped under it (use 55 s loops to be safe under the documented 60 s). The agent cannot work during the wait. Needs from vox: a `--wait --timeout` under the limit, setup text for `tool_timeout_sec`, and optionally a `codex queue` shim that gives idle wake-up. Mid-turn delivery needs the async `PostToolUse` hook.

## OpenCode

Version v2.6.5, 2026-12-19. Repo now `anomalyco/opencode` (the old `sst/opencode` URL redirects). **`npm i opencode-ai` installs 1.19.6, the old line; v2 installs with `curl -fsSL https://opencode.ai/v2/install | bash`** ([llms.txt](https://opencode.ai/llms.txt) **[documented]**). Everything below is v2 and not checked on v1.

**1. Time limits**
- MCP call. `mcp.timeout.execution` defaults to 12 hours, per server overridable in config; the user sets it ([docs](https://opencode.ai/docs/mcp-servers.md) **[documented]**, [source](https://github.com/anomalyco/opencode/blob/224ee6e/packages/core/src/mcp/client.ts#L79-L82) **[source]**). A server attached by the app gets 10 minutes (same file, line 82).
- Shell. Foreground default 2 minutes; the model may pass `timeout` up to 10 minutes. After that the command **moves to the background** and the call returns "Command moved to the background (shell ID …)" ([source](https://github.com/anomalyco/opencode/blob/224ee6e/packages/core/src/tool/plugin/shell.ts#L36-L40) **[source]**; [docs](https://opencode.ai/docs/tools.md) **[documented]**). With `background: true` there is no timeout unless one is given.

**2. Keeping working**
- Yes. A background command returns at once, and "you will be notified when they complete" ([docs](https://opencode.ai/docs/tools.md) **[documented]**). The completion becomes a synthetic message that wakes the session unless it is torn down ([source](https://github.com/anomalyco/opencode/blob/224ee6e/packages/core/src/tool/plugin/shell.ts#L252-L300) and [synthetic.ts](https://github.com/anomalyco/opencode/blob/224ee6e/packages/core/src/session/synthetic.ts#L45-L50) **[source]**). Idle sessions: woken.
- Subagents always run in the background and report back when idle ([docs](https://opencode.ai/docs/tools.md) **[documented]**).

**3. Push**
- **`POST /api/session/:sessionID/synthetic`** with `text`, optional `delivery` (`steer` default: "before the agent's next model call, even mid-work"; `queue`: after current work) and `resume` (false stores it without starting the agent). "Starts the agent unless resume is false" ([source](https://github.com/anomalyco/opencode/blob/224ee6e/packages/protocol/src/groups/session.ts#L460-L495), [Delivery](https://github.com/anomalyco/opencode/blob/224ee6e/packages/schema/src/session-inbox.ts#L11-L15) **[source]**). A repeated `id` is ignored, so retries are safe.
- Reaching it: by default every local client uses one shared background server ([docs](https://opencode.ai/docs/cli.md) **[documented]**); `opencode api post <path> --data` handles discovery and auth ([source](https://github.com/anomalyco/opencode/blob/224ee6e/packages/core/src/plugin/skill/opencode.md#L105-L125) **[source]**). `--standalone` gives a private server the Daemon could not find.
- The session ID reaches shell commands as `OPENCODE_SESSION_ID` ([source](https://github.com/anomalyco/opencode/blob/224ee6e/packages/core/src/tool/plugin/shell.ts#L86) **[source]**).
- A server plugin can call `ctx.session.synthetic(...)` ([docs](https://opencode.ai/docs/build/plugins/server.md) **[documented]**). Neither route is marked experimental in the docs I read.

**4. Verdict: works** on v2. A 12 h MCP wait is fine, background shell wake is native, and push is a single HTTP call. Needs from vox: `vox agent register` reading `OPENCODE_SESSION_ID`; the Daemon posting with `opencode api`/HTTP; password and URL discovery handled. v1 users: unknown.

## GitHub Copilot CLI

Version 1.0.129, 2026-12-18. Closed source; the repo holds only the README and [changelog](https://github.com/github/copilot-cli/blob/49a60cb/changelog.md). `copilot help <topic>` output **[tested]** (installed from npm in scratch, help only).

**1. Time limits**
- MCP call: `timeout` per server, default 180 s. A call that keeps sending progress notifications is cancelled at 10 times that (30 min by default) ([release notes](https://github.com/github/copilot-cli/blob/49a60cb/changelog.md) entry "An MCP tool call that keeps emitting progress notifications…" **[documented]**). The user sets it. What the agent sees on timeout: not documented.
- Shell: the tool has `mode: "async"` and `detach: true` (`copilot help acp`, installed 1.0.129 **[tested]**). The default sync timeout is not documented (the release notes only say it was "lowered") **[unverified]**.

**2. Keeping working**
- Yes. Async shells run while the agent works. When one finishes, a new turn starts ("the turn that starts when a background shell command finishes", release notes 1.0.129 **[documented]**); batching waits 1 s by default (`COPILOT_NOTIFICATION_BATCH_MAX_WAIT_SECONDS`, `copilot help environment` **[tested]**). In plain `-p` mode the CLI exits after waiting up to 600 s for background tasks (`COPILOT_TASK_WAIT_TIMEOUT_SECONDS` **[tested]**). Idle interactive session: wake is implied by the note above but not stated; one note says in `--autopilot`, completions arriving after a run stops are held for your next message **[unverified]**.
- Subagents and background agents exist ([`/tasks`](https://github.com/github/copilot-cli/blob/49a60cb/changelog.md) **[documented]**).

**3. Push**
- **Extensions** (Node child process; `joinSession()` attaches to the foreground session; the SDK's `session.send({ prompt, mode })` with `"immediate"` = "Inject mid-turn without aborting", `"enqueue"` = default, next turn) ([SDK docs](https://github.com/github/copilot-sdk/blob/9e7b826/nodejs/docs/extensions.md), [types](https://github.com/github/copilot-sdk/blob/9e7b826/nodejs/src/types.ts#L3692) **[source]**; [compat page](https://docs.github.com/en/copilot/how-tos/copilot-sdk/troubleshooting/sdk-and-cli-compatibility) **[documented]**). **`copilot help extensions` says "Extensions are experimental: start the CLI with --experimental"** **[tested]**, and each launch is approved by the user once.
- Whether `send` on an idle session starts a turn: a send is a prompt, so likely yes; not tested **[unverified]**.
- Config hooks (`~/.copilot/hooks/*.json`): `agentStop` with `block` "forces another agent turn using `reason` as the prompt"; `postToolUse` and `userPromptSubmitted` may add `additionalContext`; `timeoutSec` default 30; no async option documented ([hooks reference](https://docs.github.com/en/copilot/reference/hooks-reference) **[documented]**, `copilot help hooks` **[tested]**). A waiting `agentStop` hook is possible but capped by `timeoutSec`; the max is not documented.
- `copilot --ui-server` lets SDK clients attach to the interactive session (release notes only, not in `--help`) **[documented, thin]**. `--acp` has `_session/steering`, but it answers "promptRequired" when idle (`copilot help acp` **[tested]**).
- Session ID: hooks get `sessionId` on stdin. Whether shell commands see it in an env var: **[unverified]**.

**4. Verdict: works with limits.** The wait works as a background async shell with a native wake, which is the best fit of the four. Push needs an experimental extension. Needs from vox: tell the agent to run `vox inbox --wait` with `mode: "async"`; setup text for `timeout`; optional extension, labelled experimental.

## Cursor (editor agent and CLI)

**Warning: the docs moved.** `cursor.com/docs/*` and `docs.cursor.com` redirect (308) to `docs.grok.com/build`; `cursor.com/changelog` shows "Cursor is now Grok Build" and gives no date or naming details **[tested]** (curl and fetch, 2026-12-19). Those docs still use `.cursor/hooks.json` and `CURSOR_AGENT`, so I treat them as Cursor's. The CLI named in the ticket may be the `grok` Terminal UI; `cursor.com/cli` still shows an `agent` window. **I could not confirm that they are the same product.** Docs give no version for the editor.

**1. Time limits**
- TUI MCP: `tool_timeout_sec` default 6000, `startup_timeout_sec` 30, set by the user in `~/.grok/config.toml` ([docs](https://docs.grok.com/build/features/mcp-servers.md) **[documented]**).
- Editor MCP, and shell timeouts in both: **not documented** in the pages I read ([terminal](https://docs.grok.com/build/agents-window/agent/tools/terminal.md), [mcp](https://docs.grok.com/build/agents-window/mcp.md)) **[unverified]**.

**2. Keeping working**
- TUI: the agent starts long commands as background tasks and "collects their output when needed"; `Ctrl+B` demotes a foreground command. Nothing says finishing wakes the agent **[unverified]** ([docs](https://docs.grok.com/build/features/background-tasks.md) **[documented]**). Subagents and agent-to-agent messages exist ([docs](https://docs.grok.com/build/features/agent-messaging.md)).
- A TUI **monitor** attaches to a script: "each line the script prints becomes a notification in the conversation" and "every output line interrupts the conversation". Idle wake: not stated **[unverified]**.
- Editor: queue a message, or steer at the next tool call ([docs](https://docs.grok.com/build/agents-window/agent/overview.md) **[documented]**).

**3. Push**
- No documented way for another local process to message a running session. The Agent SDK creates its own agents (`Agent.create`, `send`), it does not attach to an open one ([docs](https://docs.grok.com/build/agents-window/sdk/typescript.md) **[documented]**). Remote Control is for the phone app on the same account ([docs](https://docs.grok.com/build/features/remote-control.md)). Not usable by vox.
- Hooks (editor): `stop` may return `followup_message`, which is auto-submitted as the next user message, limit 5 per script unless `loop_limit` is changed (`null` = none); `postToolUse` may return `additional_context` ([docs](https://docs.grok.com/build/agents-window/hooks.md) **[documented]**). TUI: `Stop` and `PostToolUse` default to 600 s timeouts; follow-up on `Stop` is not listed in the TUI output contract **[unverified]** ([docs](https://docs.grok.com/build/features/hooks.md)). A waiting hook is the only route; none tested.

**4. Verdict: unknown.** The MCP wait fits the TUI's 6000 s limit, but the editor's limits and wake behaviour are not documented, and the product naming is in flux. The spec should not claim Cursor in v1.

## Not verified

- Every claim is from docs or source; no agent loop was run, because none of these runs without a model account.
- Codex: which exec variant is default; whether a background terminal exit wakes the agent; whether a second app-server client may `turn/steer`; whether `codex queue` reaches a TUI session started plainly with `codex`; the 60 versus 300 s mismatch.
- OpenCode: v1 behaviour; how a local client finds the shared server and password; whether `synthetic` is stable (no "experimental" label seen).
- Copilot: default sync shell timeout; error text on MCP timeout; `agentStop` hook maximum timeout; whether `send` wakes an idle session; whether shells see the session ID; whether extensions leave experimental soon.
- Cursor: all editor limits; the CLI's identity; idle wake for monitors and background tasks; stop-hook follow-up in the TUI.
- Wake-on-idle for hook-based tricks in Codex, Copilot and Cursor (a hook that waits for a message) is reasoned from the docs, not seen.

## Tests to run later

Stand-in: `wait.sh` that sleeps N seconds then prints `INBOX: hello`. Use a throwaway HOME/config dir. Ask the agent: "run `./wait.sh 90`, keep editing `notes.txt` meanwhile, then tell me what it printed."

1. **MCP timeout, all four.** A tiny MCP server with one tool that sleeps N seconds. Try N = 50, 70, 200, 400. Record when each harness cuts it and the text the agent sees. Expect: Codex cut at 60 or 300 (settle the mismatch); Copilot 180; OpenCode and Cursor TUI no cut.
2. **Shell, all four.** Run `wait.sh 90` and `wait.sh 400` as plain and as background commands. Record whether the agent keeps working and whether it is woken when the script exits, with the session idle (wait 2 minutes with no typing).
3. **Codex push.** Start `codex` normally (no `--no-daemon`), note `$CODEX_THREAD_ID` from a shell command, wait for the turn to end, then `codex queue --thread $ID --message "hello"`. Expect a new turn. Repeat while a long turn runs; expect delivery after it. Then add an async `PostToolUse` hook that prints `additionalContext` and check mid-turn arrival.
4. **OpenCode push.** On v2: `opencode api post /api/session/$OPENCODE_SESSION_ID/synthetic --data '{"text":"hello"}'` with the agent idle, then mid-work; repeat with `"delivery":"queue"`. Check it works with `--standalone` and password-protected servers.
5. **Copilot push.** `copilot --experimental`, write an extension that calls `session.send("hello", mode "immediate")` after a timer, idle and mid-turn. Then a config `agentStop` hook that sleeps 60 s and blocks with a reason.
6. **Cursor.** Confirm the CLI name and version (`agent --version` or `grok --version`). In the TUI ask for a monitor on `./wait.sh 90` and check idle wake. Try a `Stop` hook with `followup_message` after a wait.

Setup friction: costs and sign-ins aside, OpenCode v2 needs its curl installer, not npm, and Cursor's docs now live under another brand, so every later check needs its names re-confirmed.
