# Codex

vox delivers spoken messages to Codex sessions by pushing them with `codex queue`.

## Set up

```
vox install codex
```

This adds `SessionStart` and `SessionEnd` hooks to `~/.codex/hooks.json` (or
`$CODEX_HOME/hooks.json`), keeping any hooks already there. Open `/hooks` in Codex once
to trust them. The agent switch `daemon.agents_allowed` must be on.

Each Codex session then registers with its thread ID, folder, tty and terminal
environment. The hooks never fail a session: with no Daemon running they do nothing.

## How a message arrives

The Daemon runs `codex queue --thread <id> --message <text>`.

- **Idle session:** the message starts a turn. The session wakes.
- **Working session:** the message waits for the turn to end, then Codex runs it.
  **Mid-turn messages wait for the turn to end.** Codex has no push into a running turn
  that vox can use yet.

`codex queue` needs Codex's shared background server, which an interactive `codex`
starts by default. A session started with `--no-daemon` cannot be pushed to. When a push
fails, the message stays in the Inbox.

Turn the adapter off with `vox config set adapters.codex false`.

## Checked only against a faked `codex`

The tests drive the adapter against a stand-in `codex` command. Before release, run the
"Tests to run later" in `docs/research/inbox-delivery-other-harnesses.md` (Codex push)
with a real model on a signed-in Codex.
