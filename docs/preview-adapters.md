# Copilot CLI and Cursor (preview)

Both are **preview** and **`wait_only`**: neither harness lets vox push into a
session, so the core never calls `deliver`. A message waits in the Inbox until the
session's waiting call (`vox inbox --wait`, which returns `[]` after 55 s) picks it up.

| | Copilot CLI | Cursor |
|---|---|---|
| Install | `vox install copilot` | `vox install cursor` |
| Writes | `~/.copilot/hooks/vox.json` (`$COPILOT_HOME`) | `~/.cursor/hooks.json` (merged), `~/.cursor/mcp.json` (adds the `vox` server) |
| Registers | `sessionStart` hook → `vox hook copilot start` | `sessionStart` hook → `vox hook cursor start` |
| Closes | `sessionEnd` | `sessionEnd` |
| Waiting call | `vox inbox --agent <id> --wait` as a background (async) shell; when it ends Copilot wakes the agent | MCP tool `inbox` with `wait=true`, held open by the agent |
| `wakes_idle` | yes (a finished background shell starts a turn) | no (an MCP call only runs inside a turn) |

The start hook prints the agent's instructions (its ID and how to wait) as hook
context: `additionalContext` for Copilot, `additional_context` (plus `env.VOX_AGENT`)
for Cursor. A hook never fails the harness: with no Daemon running it exits 0, silently.

## Unverified (live check needed)

- Cursor's docs moved to `docs.grok.com/build/agents-window/` (product now "Grok Build");
  hook and MCP names above follow those pages. No tool-call timeout is documented
  for Cursor's MCP, so the 55 s wait may not fit; the editor's limit is unknown.
- Copilot: that `sessionStart` output `additionalContext` reaches the model, that
  `sessionEnd` exists and runs, and that a finished async shell wakes an idle session
  are from research notes and not confirmed in GitHub's hooks docs.
- Neither harness's session ID reaches shells in env (unverified), so the agent is
  told its ID by the start hook.
