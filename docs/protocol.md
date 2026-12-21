# vox protocol (preview)

> **Preview.** This protocol may change until vox 1.0. The public contract is
> `vox <command> --json` and the MCP tools (`vox mcp`). The Daemon's own socket is private.

Every reply carries `"protocol": 1`, separate from the package version: additions keep
the number, removals or changes bump it. JSON Schemas for every reply are generated
from the code into [`schemas/`](../schemas) and checked in CI (`just schemas-check`).

## Envelope

Success: `{"protocol": 1, "ok": true, ...fields of the operation}`.

Failure: `{"protocol": 1, "ok": false, "error": {"kind": "<kind>", "message": "<how to fix it>"}}`.

On the CLI, `--json` prints the reply on stdout. A failure also exits non-zero.

## MCP

`vox mcp` runs an MCP server on stdio. Each operation is a tool named `vox_<op>`
(`vox_status` for `vox status`), generated from the operation registry. A tool returns
the same JSON as the command's `--json` output. A failure is an MCP tool error whose
text is the same error JSON the CLI prints. The MCP server only talks to a running
Daemon; it never starts one.

## `vox status --json`

Daemon, mic, mute and pending Questions. Schema: [`schemas/status.json`](../schemas/status.json).

```json
{
  "protocol": 1,
  "ok": true,
  "daemon": {"version": "0.3.0", "pid": 4242},
  "uptime_seconds": 90,
  "mic": "idle",
  "muted": false,
  "pending_questions": 0,
  "questions": [],
  "settings_error": null,
  "settings_warnings": []
}
```

`questions` lists each pending Question: `{id, agent_id, agent, text, time,
expires_at}`, oldest first (`expires_at` is null without a timeout).

`settings_error` is set when the settings file is invalid (the last good settings keep
running); `settings_warnings` lists keys this Daemon does not know.

## Dictating by hand

`vox start`, `vox stop` and `vox text` (each takes `--json`). One Dictation runs at a
time: `start` while one runs fails `mic_busy`; `stop` with none running fails
`invalid_request`. Audio between the Daemon's mic and its speech parts is 16 kHz mono
16-bit PCM. Schemas: [`start.json`](../schemas/start.json),
[`stop.json`](../schemas/stop.json), [`text.json`](../schemas/text.json).

```json
{"protocol": 1, "ok": true, "dictation_id": "3fa9c1b2"}
{"protocol": 1, "ok": true, "dictation_id": "3fa9c1b2", "text": "hello there"}
{"protocol": 1, "ok": true, "text": "hello there"}
```

`start`, `stop` and `text` reply in that order. `text` is empty before any Dictation.

## `vox config list|get|set --json`

Settings live in one TOML file at the OS config path, owned by the Daemon. Keys are
dotted (`speaking.voice`). Schemas: [`config_list.json`](../schemas/config_list.json),
[`config_get.json`](../schemas/config_get.json),
[`config_set.json`](../schemas/config_set.json).

- `config_list` → `{path, settings, restart_only, pending_restart, warnings, error}`
- `config_get {key}` → `{key, value, restart_only, pending_restart}`
- `config_set {key, value, who}` → `{key, value, restart_only, message}`; `who` names
  the person, CLI or agent for the log (default `cli`). Restart-only settings reply
  `"message": "takes effect on restart"`.
- Over MCP, `vox_config_list/get/set` return the same JSON. The Surface sets `who` to
  `agent <name>` itself (the name is the optional `who` argument, else the MCP client's
  name), so an agent cannot pose as the person. An agent's change is logged with that
  `who` and shows an on-screen notice ("Travel set voice → alba"); nothing is spoken.
  Changes are global: no per-agent overrides.

`vox config edit` opens the file in `$VISUAL`/`$EDITOR`; the Daemon picks up the edit.

## Agents and the Inbox

Agent access is off until the person allows it once, with
`vox config set daemon.agents_allowed true`; until then every agent call fails
`agents_not_allowed`. An agent reads only the messages addressed to it.

- `vox agent register [--session S] [--harness H] [--folder F] [--tty T]` /
  `vox_register {session, harness, folder, tty, env}` →
  `{agent_id, name, resumed, delivery}`. The same `harness` + `session` gets the same
  agent ID and Inbox back (`resumed: true`). The Daemon names agents after the folder
  (`vox`, then `vox 2`); a closed session keeps its name. `delivery` is how the
  harness's adapter reaches the session (`wakes_idle`, `mid_turn`, `wait_only`), or
  null when no adapter serves it. Schemas: [`register.json`](../schemas/register.json),
  [`register_args.json`](../schemas/register_args.json).
- `vox agent unregister AGENT` / `vox_unregister {agent}` → `{agent_id}`: the session
  closed; its messages wait for it to resume.
- `vox inbox --agent AGENT [--wait] [--timeout S] [--all]` /
  `vox_inbox {agent, wait, timeout, all}` → `{messages: [{id, kind, question_id, text,
  time}]}`. `kind` is `answer`, `message` or `expired`. Reading marks messages
  delivered; `--all` re-reads delivered ones. `--wait` holds the call until a message
  arrives or `--timeout` seconds pass (default `[inbox] waiting_call_seconds`, 55),
  then returns `[]`; call again. `$VOX_AGENT` stands in for `--agent`.
  Schemas: [`inbox.json`](../schemas/inbox.json), [`inbox_args.json`](../schemas/inbox_args.json).

Messages and agents survive a Daemon restart and are deleted after
`[inbox] message_lifetime_days` (7); a session closed that long is forgotten, and its
ID then fails `unknown_agent`. Each operation's arguments have a JSON Schema,
`<op>_args.json`, which is also the MCP tool's input schema.

## Questions

- `vox ask TEXT --agent AGENT [--timeout S] [--open-mic]` / `vox_ask {agent, text, timeout, open_mic}` →
  `{question_id}` at once. The agent keeps working; the person answers with both agent
  keys (a notification says so) and the answer arrives in the agent's Inbox as an
  `answer` message carrying `question_id`. With `--timeout` (default `[questions]
  timeout_seconds`, 0 = off) an unanswered Question becomes an `expired` message.
  vox speaks it at once, name first ("Travel asks: ..."), unless speech is muted or
  off; the notification is shown either way. With `--open-mic` (and `[questions]
  open_mic` on, the default) the mic opens when the speaking ends and the answer, said
  aloud, ends after `[questions] answer_silence_seconds` (1.5) of quiet and goes to
  the agent that asked. If nobody speaks for `[questions] open_mic_silence_seconds`
  (10, 0 = never) the mic closes and the Question stays pending. A dictation key
  pressed while a reply or Question plays cuts it off at once (Barge-in; it is not
  replayed) and starts listening; pressed while the mic listens for an answer it takes
  the mic. Either way the Question stays pending.
  Schemas: [`ask.json`](../schemas/ask.json), [`ask_args.json`](../schemas/ask_args.json).
- `vox cancel QUESTION` / `vox_cancel {question}` → `{question_id}`; `unknown_question`
  if it is not waiting (answered, expired or withdrawn already).
  Schemas: [`cancel.json`](../schemas/cancel.json), [`cancel_args.json`](../schemas/cancel_args.json).

Questions queue in the Daemon (oldest answered first), survive a restart and are
deleted after `[inbox] message_lifetime_days`. Both agent keys with no Question
waiting do nothing yet.

## Errors

Schema: [`schemas/error.json`](../schemas/error.json). Each `message` says how to fix
the problem; match on `kind`, not on the message.

| `kind` | Meaning |
|---|---|
| `daemon_not_running` | No Daemon answers. Start it with `vox daemon`. Every command fails this way when no Daemon runs. |
| `agents_not_allowed` | The person has not allowed agents (`daemon.agents_allowed`). |
| `mic_permission_needed` | vox has no microphone permission. |
| `mic_busy` | The mic is in use (hand dictation only). |
| `unknown_agent` | No agent has that ID (never registered, or forgotten). |
| `unknown_question` | No pending Question has that ID. |
| `invalid_request` | The request is malformed or names no such operation. |
| `unknown_setting` | No setting has that key. |
| `invalid_setting` | The value does not fit the setting. |
| `settings_invalid` | The settings file is invalid, so changes are refused until it is fixed. |

## The local connection (private)

One request line, one reply line, newline-delimited JSON; the Daemon listens only on
this machine (a Unix socket in `$VOX_HOME`, default `~/.vox`, mode 0600; TCP on
127.0.0.1 on Windows). Request: `{"protocol": 1, "op": "status", "args": {}}`.
Only one Daemon runs per person: a second `vox daemon` refuses to start.

## Dictating with hotkeys

The Daemon watches the keyboard (Mac: Accessibility permission) and uses the `[keys]`
settings. Hold `keys.paste` (Right Command) to dictate and paste at the cursor on
release; hold `keys.paste_and_enter` (Right Option) to paste and press Return; tap
`keys.toggle` (Right Control) to start a Dictation and tap it again to stop and paste.
Any other key pressed during a held Dictation cancels it. The previous clipboard is put
back about 0.4 s after the paste, unless something new was copied meanwhile. While the
mic is live (hotkey or `vox start`) an on-screen indicator shows and a start sound plays.
`keys.*` changes apply at once; a value naming no keys or an unknown one (the keys are
the modifiers, `space` and `f1`..`f12`) is refused `invalid_setting`.

Without Accessibility the Daemon still runs: it shows a notice saying how to grant it
and the hotkeys stay off. That is the `accessibility_permission_needed` error kind.

## Privacy and reports

`vox status --json` gains `update_available` (a newer released version, or `null`) from
the daily update check, which `daemon.check_for_updates` turns off. A crash inside an
operation answers `internal_error`; the crash report is written to the Daemon's log
folder (type and frames, no message). `vox report [--output FILE]` is local only, with
no protocol operation: it zips the version, OS, settings, logs without `debug` lines
and crash reports.

## Speaking: `say`, `mute`, `unmute`

`vox say --agent <id> "<text>"` (MCP `vox_say`) returns an `id` at once and queues the
update to be spoken, the agent's name first. Replies play one at a time, wait while
the person is dictating, and the mic is closed while vox speaks. `text` is at most 500
characters. `dropped` is true when the update will never be heard: the person has muted
speech, or `speaking.enabled` is off. Needs agents allowed, like every agent call.

`vox mute` (MCP `vox_mute`) silences every agent: what plays stops and what waits is
dropped; updates sent while muted are dropped, not played later. `vox unmute` is the
person's command only: there is **no** `vox_unmute` MCP tool. Mute is state kept across
restarts, not a setting, so `config set` cannot reach it. `vox status` shows it as
`muted`. Schemas: [`say.json`](../schemas/say.json), [`say_args.json`](../schemas/say_args.json),
[`mute.json`](../schemas/mute.json), [`unmute.json`](../schemas/unmute.json).

```json
{"protocol": 1, "ok": true, "id": "9c1d0e2a", "dropped": false}
{"protocol": 1, "ok": true, "muted": true}
```
