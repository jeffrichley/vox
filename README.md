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
