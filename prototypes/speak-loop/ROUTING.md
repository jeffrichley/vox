# PROTOTYPE: voice with several agents running

Throwaway code for [Prototype routing voice across several running agents](https://github.com/jeffrichley/vox/issues/97). Never merged. Knows the focused pane only in herdr. Set-up and permissions are in `README.md`. State is in `~/.vox-prototype-routing-wipe-me`.

## Run

Quit any other vox Daemon first, and use new Claude sessions: ones started with the older plugin aren't seen.

```sh
cd ~/workspaces/ai/tools/vox/.claude/worktrees/routing/prototypes/speak-loop
./daemon.py --mic MacBook                    # plus your --voice
```

In three herdr panes, two of them in the same repo:

```sh
claude --plugin-dir ~/workspaces/ai/tools/vox/.claude/worktrees/routing/prototypes/speak-loop/plugin
```

## Who gets your words (hold both right keys)

A label on screen shows who, and why, before you talk. The first rule that fits wins:

1. **picked**: press its number while holding the keys
2. **named**: start with "Travel, ...", "hey travel ..." or "tell travel to ..."
3. **focused**: the agent in the focused pane, even if another one just spoke
4. **asked / just spoke**: with no agent in focus, the one whose Question ended under 30 s ago, or whose update ended under 8 s ago
5. **only one**: the only agent with a Question waiting, or the only one running
6. otherwise vox keeps your words for 10 s and asks for a number

An answer without keys, after a Question opens the mic, always goes to the agent that asked.

If that agent has a Question waiting, your words answer it.

Agents are called by their repo. A second one in the same repo gets its tab's name or a number: "vox", "vox 2". Tell an agent "call yourself docs" to rename it.

## Who speaks

One at a time. Questions before updates, the focused agent first, then the oldest. vox says the agent's name first: "Travel asks: ...".

## Change rules while it runs

`V=plugin/bin/vox`, then:

| | |
|---|---|
| `$V set who voice` | a voice per agent instead of the name (`name`, `voice`, `both`, `none`) |
| `$V set unsure last` | no rule fits: the agent you talked to last, instead of asking (`ask`, `last`) |
| `$V set question_s 30`, `update_s 8` | how long rule 4 lasts |
| `$V agents` | who is running |

Every routed message and the rule that chose it goes to `routes.jsonl` in the state folder.
