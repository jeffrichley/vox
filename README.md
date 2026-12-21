# vox

Local voice dictation: speak, transcribe on your own machine, and have the text typed
where your cursor is.

Being rebuilt from scratch. The previous version is at the
[`pre-reboot`](https://github.com/jeffrichley/vox/tree/pre-reboot) tag.

## Development

```sh
just sync           # one .venv at the repo root
just install-hooks  # pre-commit and commit-msg hooks
just check          # the gate: lint, format, types, dead code, tests
uv run vox --help
```

## Privacy

> vox runs on your machine. Your voice is turned into text locally and the audio is never saved. vox sends nothing about you or your use anywhere: no analytics, no crash reports, no account. It goes online only to download its speech model once and to check for updates, which you can turn off. Text waiting for your agents is kept on your machine for 7 days, then deleted.

- The update check is daily, sends only the vox version and your OS, and is turned off with `vox config set daemon.check_for_updates false`.
- The Daemon log holds events, timings, errors and settings changes, never transcribed or spoken text. It is rotated and kept 7 days. `daemon.log_level debug` may log text; it is off by default and warns when on.
- A crash is written to the log folder on your machine. `vox report` bundles logs, crashes and settings, with no text, for you to attach to a GitHub issue yourself.

## Speech output

Agents speak short updates with `vox say` (or the `vox_say` tool); `vox mute` silences them all and only you can `vox unmute`. Speech runs on your machine through Pocket TTS's program, which downloads its model on first use. Voices: `anna` (default), `alba`, `george`, `michael` and `vera` are bundled; another voice downloads when you pick it with `vox config set speaking.voice <name>`, and `speaking.voice_file` points at a saved voice file.

> Speech output uses Pocket TTS by Kyutai. The model and its voices are licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).
