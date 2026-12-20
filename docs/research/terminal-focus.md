# Which terminals can tell vox the agent in focus

Research for [#107](https://github.com/jeffrichley/vox/issues/107). Checked 2026-12-20 on macOS 26.6.2 against primary sources (vendor docs, source code, the apps' own scripting dictionaries). Vocabulary follows `GLOSSARY.md`.

## Summary

- **Two questions, two answers.** (1) *Which pane is focused?* Each terminal answers differently, or not at all. (2) *Which pane is this agent in?* One recipe works almost everywhere: the SessionStart hook records the session's environment and its tty, and the Daemon joins on whichever key the terminal reports.
- **The hook has no tty of its own.** Claude Code runs command hooks "without a controlling terminal" on macOS and Linux, so `tty` and `/dev/tty` fail ([hooks docs](https://code.claude.com/docs/en/hooks.md)). The hook can read the tty of the Claude Code process instead: `ps -o tty= -p $CLAUDE_PID`. `CLAUDE_PID` is set in hook subprocesses ([env vars docs](https://code.claude.com/docs/en/env-vars.md)). Checked locally: the hook's own tty was `??`, the Claude process's tty was a real `ttysNNN`.
- **The tty is the best join key.** iTerm2, Terminal.app, WezTerm (unix), Ghostty (main only, unreleased) and tmux all report a pane's tty. kitty and herdr report an id instead (`KITTY_WINDOW_ID`, `HC_TERMINAL_ID`).
- **Query on key-down only.** The Daemon notes the focus when the dictation keys go down (decided in #97), so no terminal needs to push focus events. One query per press; ≤ 100 ms is fine.
- **Nesting works through tmux's client tty.** tmux reports each attached client's tty, which is the outer terminal's pane tty. Join outer terminal → tmux client → the client's active pane → the agent whose tty is that pane's tty.
- **Recommendation:** v1 ships herdr (done), tmux, iTerm2, Terminal.app and Ghostty; WezTerm and kitty are the same interface and cost about 30 lines each. VS Code needs a small extension (after v1). Claude desktop cannot be done; it falls to the fallback. Details below.

## Per terminal

Latency: only measured where a terminal was running or the tool is local. "Not measured" = the app was not running and I may not launch it.

### herdr (reference, from the prototype)

| | |
|---|---|
| Focused pane readable? | Yes: `herdr-app status`, JSON `agent` field. About 10 ms (from #97's prototype, `daemon.py`). |
| Tie to the session? | Yes: env `HC_TERMINAL_ID` equals `status.agent`. |
| Permissions | None beyond the CLI. Prototype first checks that the frontmost app is `dev.herdr.app`. |
| Linux / Windows | Not checked. |
| Caution | Panes inside herdr report `TERM_PROGRAM=ghostty` (observed locally). Check `HC_TERMINAL_ID` before `TERM_PROGRAM`. |

### tmux

| | |
|---|---|
| Focused pane readable? | Yes, from outside, with no permissions: `tmux list-clients -F '#{client_tty} #{client_flags} #{session_name}'` and `tmux display-message -c <client_tty> -p '#{pane_id} #{pane_tty} #{pane_pid}'`. **Measured: 4 ms** per call on an isolated server (tmux 3.7c, own `-L` socket, killed afterwards). |
| Which client is focused? | The `focused` flag appears in `client_flags` ([tmux source `server-client.c`](https://github.com/tmux/tmux/blob/master/server-client.c): `if (c->flags & CLIENT_FOCUSED) strlcat(s, "focused,", ...)`). It is set only when `set -g focus-events on` and the outer terminal reports focus (DECSET 1004). **Not runtime-tested:** I had no attached client. Without it, fall back to the client with the newest `client_activity`. |
| Tie to the session? | Yes, three ways: env `TMUX_PANE` (`%3`, [tmux man page](https://man.openbsd.org/tmux)), env `TMUX` (socket path, to pick the right server), and `pane_tty` equal to the agent's tty (checked locally: `list-panes -F '#{pane_tty}'` returns `/dev/ttysNNN`). |
| Permissions | None. Needs `focus-events on` for the focused flag; Claude Code's own [terminal docs](https://code.claude.com/docs/en/terminal-config.md) already recommend it. |
| Linux / Windows | Linux and macOS yes. Windows only inside WSL. |
| Notes | Several servers (`-L`, `-S`): list `TMUX` socket paths from the agents' anchors and query each. The `pane_tty` is the *inner* pty, not the outer terminal's. |

### iTerm2 (3.7.3 installed)

| | |
|---|---|
| Focused pane readable? | Yes, two ways. AppleScript (listed as "Deprecated" in the [docs](https://iterm2.com/documentation-scripting-fundamentals.html), but the installed dictionary has it): `tty of current session of current window`, plus `frontmost`. Python API: `iterm2.FocusMonitor` pushes `active_session_changed`, `selected_tab_changed`, `window_changed` ([docs](https://iterm2.com/python-api/focus.html)). Latency: not measured (app not running). |
| Tie to the session? | Yes: env `ITERM_SESSION_ID` (string present in the binary; format `w0t0p0:<UUID>` from memory, unverified), session `unique ID` and `tty` (installed `sdef`), `jobPid` and `tty` variables ([variables docs](https://iterm2.com/documentation-variables.html)). |
| Permissions | AppleScript: macOS Automation prompt ("An application in iTerm2 wants to use AppleScript"). Python API: an iTerm2 setting that enables the API server; `EnableAPIServer` is `1` on this Mac, so the key is that setting (inferred, not in the docs I fetched). |
| Linux / Windows | macOS only. |

### Terminal.app (2.15)

| | |
|---|---|
| Focused pane readable? | Yes by AppleScript: window `frontmost`, tab `selected`, tab `tty`, tab `processes`, tab `history` (`sdef` of the installed app). Terminal.app has no splits, so "focused pane" is the selected tab of the frontmost window. Latency: not measured (Automation prompt; see Untested). |
| Tie to the session? | Yes by tty (`tty of selected tab`). `TERM_SESSION_ID` is set (string in the binary) but does not appear in the dictionary, so use tty. |
| Permissions | Automation consent for the Daemon's host app, per target app. No Accessibility. |
| Linux / Windows | macOS only. |

### Ghostty (1.3.1 installed; running 1.3.2-dev in main)

| | |
|---|---|
| Focused pane readable? | Yes by AppleScript, since 1.3.0. Installed `sdef`: application `front window` → window `selected tab` → tab `focused terminal` → terminal `id`, `name`, `working directory`. Not running now, so **untested**; speed not measured. Disabled by config `macos-applescript = false`; default `true` ([Config.zig](https://github.com/ghostty-org/ghostty/blob/main/src/config/Config.zig)). |
| Tie to the session? | **Weak in 1.3.1.** The terminal object has no `pid` or `tty` (checked in the installed `sdef`). Ghostty sets no per-surface id env var (`TERM_PROGRAM=ghostty` and `GHOSTTY_*` resource paths only; [Exec.zig](https://github.com/ghostty-org/ghostty/blob/main/src/termio/Exec.zig)). `pid` (foreground process) and `tty` were added on main on 2026-04-20 ([commit "add pid and tty properties"](https://github.com/ghostty-org/ghostty/commits/main/macos/Sources/Features/AppleScript/ScriptTerminal.swift)), after 1.3.1. With 1.3.1 only `working directory` (ambiguous for two sessions in one repo) and the title are usable. |
| Permissions | Automation prompt ("A program running within Ghostty would like to use AppleScript", from its Info.plist). |
| Linux / Windows | The scripting dictionary is macOS-only. Linux would need another route (not researched). No Windows build. |

### WezTerm (20240203-110809-5046fc22 installed)

| | |
|---|---|
| Focused pane readable? | Yes through `wezterm cli`. `list --format json` gives `window_id`, `tab_id`, `pane_id`, `is_active`, `is_zoomed`, `tty_name`, `cwd` ([list.rs](https://github.com/wezterm/wezterm/blob/main/wezterm/src/cli/list.rs)). `is_active` is per tab, not window focus. Focus comes from `list-clients`: its FOCUS column is each client session's focused pane id ([docs](https://github.com/wezterm/wezterm/blob/main/docs/cli/cli/list-clients.md); I did not see the JSON field name). The [CLI docs](https://github.com/wezterm/wezterm/blob/main/docs/cli/cli/index.markdown) say `wezterm cli` itself takes the most recently interacted client's focused pane as its default. Not runtime-tested. |
| Tie to the session? | Yes: env `WEZTERM_PANE` ([same CLI docs](https://github.com/wezterm/wezterm/blob/main/docs/cli/cli/index.markdown)), or `tty_name` (unix only; [get_tty_name](https://github.com/wezterm/wezterm/blob/main/docs/config/lua/pane/get_tty_name.md)). |
| Permissions | None. The CLI talks to the GUI's unix socket. |
| Linux / Windows | Yes on all three; `tty_name` unavailable on Windows. |
| **Why `wezterm cli list` failed on this Mac** | **WezTerm was not running.** The GUI process 78581 is gone (its log ends in `QuitApplication` on 2026-12-19). `~/.local/share/wezterm/default-org.wezfurlong.wezterm` is a stale symlink to `gui-sock-78581`, and the CLI logs `failed to connect to Socket(".../gui-sock-78581")`. Also, the binary is only at `/Applications/WezTerm.app/Contents/MacOS/wezterm`, not on `PATH`, so a Daemon must find it there. Whether the earlier failure had another cause is unknown; this is the state I found, read-only. |

### kitty (not installed)

| | |
|---|---|
| Focused pane readable? | Yes, but **opt-in**: `allow_remote_control` (`socket-only` is enough) plus `listen_on`, in `kitty.conf`, or the Daemon gets nothing ([remote control docs](https://sw.kovidgoyal.net/kitty/remote-control/)). `kitten @ --to unix:... ls` gives each OS window's `is_focused`, `is_active`, each window's `pid`, `cwd`, `env` ([boss.py](https://github.com/kovidgoyal/kitty/blob/master/kitty/boss.py)). Not installed, so untested; speed unknown. |
| Tie to the session? | Yes: env `KITTY_WINDOW_ID` is set in each window (see [tabs.py](https://github.com/kovidgoyal/kitty/blob/master/kitty/tabs.py)); `KITTY_LISTEN_ON` is set when listening ([child.py](https://github.com/kovidgoyal/kitty/blob/master/kitty/child.py)). |
| Permissions | No macOS prompt. The opt-in config is the friction. |
| Linux / Windows | Linux and macOS ([kitty docs](https://sw.kovidgoyal.net/kitty/)); no Windows. |

### VS Code integrated terminal (1.151.1 installed)

| | |
|---|---|
| Focused pane readable? | **Not from outside.** VS Code has no external query API. Only an extension can ask: `window.activeTerminal` is "the one that currently has focus or most recently had focus"; `onDidChangeActiveTerminal`, `Terminal.processId`, `window.state.focused` ([vscode.d.ts](https://github.com/microsoft/vscode/blob/main/src/vscode-dts/vscode.d.ts)). So the extension cannot tell "terminal focused" from "editor focused after a terminal"; it only knows the last terminal. |
| Tie to the session? | Yes by pid ancestry: `Terminal.processId` is the shell's pid, an ancestor of `CLAUDE_PID`. No terminal-id env var. |
| Permissions | None on macOS. The extension must push to the Daemon (local socket or file). |
| Linux / Windows | Extension API works on all three. |
| Note | Claude Code's own VS Code extension reads terminal commands through an MCP tool ([docs](https://code.claude.com/docs/en/vs-code-guide.md)). It exposes no focus. |

### Claude desktop app (19.39161.4 installed)

| | |
|---|---|
| Focused pane readable? | **No documented way.** Not scriptable (`sdef` error -192: no dictionary). The [desktop docs](https://code.claude.com/docs/en/desktop.md) describe panes and split view with a focused session, but no API, URL or CLI to read it. Only macOS Accessibility (window title) is left, untested. |
| Tie to the session? | Hooks still run and report env and pid. Whether `CLAUDE_CODE_ENTRYPOINT` shows the desktop app is unverified (it reads `cli` here). |
| Permissions | Accessibility for any title reading. |
| Linux / Windows | Desktop app is macOS and Windows. |

## What Claude Code itself offers

- **Nothing on focus today.** The hook input fields (`session_id`, `cwd`, `transcript_path`, ...) and the status line carry no focus or tty ([hooks docs](https://code.claude.com/docs/en/hooks.md)). No env var either.
- Claude Code does know focus in some form: its docs say a tmux pane in a window you aren't viewing sends no desktop notification, and it skips push while you are focused on the terminal ([env vars](https://code.claude.com/docs/en/env-vars.md), `CLAUDE_CODE_DISABLE_NOTIFICATION_PRESENCE_CHECK`). How is not documented. A hook field such as `terminal_focused`, or a `FocusChanged` hook event, would make every terminal integration unnecessary for Claude Code sessions. Worth asking Anthropic. It would not cover other agents on vox's open protocol.
- A hook can set the window title through `terminalSequence` (OSC 0/1/2). But Claude Code rewrites titles itself unless `CLAUDE_CODE_DISABLE_TERMINAL_TITLE=1`, so titles are a poor key.

## Fallbacks

| Fallback | Verdict |
|---|---|
| DECSET 1004 focus reporting (`ESC[I` / `ESC[O`) | Only the program reading the pane's stdin sees it. The Daemon can't read the agent's tty without stealing its input, and hooks have no tty. Usable only by Claude Code itself (above). tmux uses it to build its `focused` flag. Not a Daemon route. |
| Window title | Needs Accessibility on macOS; collides with Claude Code's own titles; the same title in two panes is ambiguous. Last resort. |
| tty access time | Looked at locally: many ttys shared one identical atime, so it does not track keystrokes. Rejected. |
| **Frontmost app + pid ancestry** (no permission) | `NSWorkspace.frontmostApplication` (in-process; 77 ms through a spawned `osascript`, far less in the Daemon) names the focused app. Walk each agent's `CLAUDE_PID` up its parents to find the app that owns it. If exactly one agent lives under the frontmost app, that is the agent. This gives app-level focus only. It breaks where the shell is not a descendant of the app: tmux servers, `wezterm-mux-server`, herdr's core (hence those need their own integration). |

**One generic fallback covers the rest, at app level.** It cannot tell two panes of one app apart. When the frontmost app holds more than one agent, the existing #97 rules apply (named, just-spoke, only one, else ask for a number).

## Recommendation

**Ship in v1 (macOS):**

1. **herdr** (built).
2. **tmux**: 4 ms, no permissions, cross-platform, and the nesting link. Highest value per line.
3. **iTerm2** and **Terminal.app**: both give `tty` of the focused session directly; one Automation prompt each.
4. **Ghostty**: the same AppleScript route. Tie by tty once a release has it; until then by working directory, honest that two sessions in one repo are ambiguous.
5. **Generic fallback** (frontmost app + pid ancestry) always on.

**Right after, same interface:** WezTerm and kitty (CLI only, no macOS permission, but kitty needs the user's `allow_remote_control` opt-in).

**Later:** VS Code extension (a small extension that pushes `activeTerminal` pid). **Not feasible:** Claude desktop until Anthropic exposes the focused session.

### Smallest shared interface

Agent side, one script in the vox plugin's SessionStart hook, no per-terminal code:

```
anchor = { claude_pid, tty (ps -o tty= -p $CLAUDE_PID), cwd,
           env: only these keys if set: HC_TERMINAL_ID, TMUX, TMUX_PANE, ITERM_SESSION_ID,
                TERM_SESSION_ID, KITTY_WINDOW_ID, KITTY_LISTEN_ON, WEZTERM_PANE, TERM_PROGRAM }
```

Re-sent on every SessionStart (`startup`, `resume`, `clear`) so a moved or cleared session stays tied.

Daemon side, one function per integration:

```
focused() -> FocusRef | None
FocusRef = { kind: str, pane_id: str | None, tty: str | None, pid: int | None }
```

The Daemon matches a `FocusRef` to anchors in this order: same `kind` + `pane_id` (herdr, tmux, kitty, WezTerm, iTerm2 session id), then `tty`, then pid ancestry. An integration that finds nothing, or whose app is not frontmost, returns `None` and the next one runs.

**Nesting.** The outer integration returns the outer pane's tty. If that tty is a tmux client's `client_tty`, the tmux integration replaces it with `display-message -c <tty> -p '#{pane_id} #{pane_tty}'` of that client, and the agent is matched on `TMUX_PANE` or `pane_tty`. The same step handles tmux inside herdr or inside kitty.

**Several windows.** Each terminal's own "front/current window" answer, gated on that app being frontmost. Several tmux clients: the one with `focused`, else the newest `client_activity`.

**Not covered:** agents over SSH (their tty and env are on another machine); Windows hooks (the `/dev/tty` limit is documented for macOS and Linux only; Windows not checked).

## Untested, and how Jeff can run it

All of these may raise a macOS Automation prompt, which is why I skipped them. Run each with the app open and an agent in the pane.

```sh
# Terminal.app
osascript -e 'tell application "Terminal" to get {frontmost of front window, tty of selected tab of front window}'
# iTerm2
osascript -e 'tell application "iTerm" to get tty of current session of current window'
# Ghostty (1.3.1: id, name, working directory only)
osascript -e 'tell application "Ghostty" to get {id, working directory} of focused terminal of selected tab of front window'
# WezTerm, with its window open (CLI is not on PATH)
W=/Applications/WezTerm.app/Contents/MacOS/wezterm
$W cli list-clients --format json; $W cli list --format json
# kitty, started with: kitty -o allow_remote_control=socket-only --listen-on unix:/tmp/kitty-vox
kitten @ --to unix:/tmp/kitty-vox ls
# tmux 'focused' flag: needs `set -g focus-events on`, attached from a real terminal
tmux list-clients -F '#{client_tty} #{client_flags}'
```

Also untested: every latency except tmux (4 ms) and `osascript` spawn (77 ms); whether the `ITERM_SESSION_ID` format is as remembered; whether Claude desktop sets a distinguishing `CLAUDE_CODE_ENTRYPOINT`; Linux and Windows behaviour of everything except what the docs state.

## New questions

1. Ask Anthropic for a focus signal in hooks. Possible, and it would make the per-terminal work optional for Claude Code.
2. Which terminals does Jeff use day to day? That sets the order of iTerm2, Terminal.app and Ghostty.
3. Does the next Ghostty release ship `tty` and `pid`? Without it, Ghostty is the weak spot on macOS.
4. Linux: what replaces AppleScript for Ghostty, and which window system calls give the frontmost app (X11 and Wayland differ)?
