# vox

Local voice dictation: capture speech, transcribe it on the machine, type the text where the cursor is. Being rebuilt from scratch; the previous version is at the `pre-reboot` tag. Set up and run per Jeff's handbook (`~/workspaces/handbook`); this file overrides it where they differ. Before changing the gate or project setup (`pyproject.toml`, `justfile`, hooks, CI), read its `python-standard.md`. The rules below are this project's own, or word-for-word copies of handbook rules an agent needs every session.

- Ticket start: a ticket is worked only once claimed. Claim it on GitHub before any work, with `gh issue edit <issue> --add-assignee jeffrichley`; under `/implement-spec`, the coordinator claims each ticket before its implementer starts. Already assigned to someone else? Stop and ask. Then branch off main (under `/implement-spec`, off the integration branch).
- Ticket done: verify before anything leaves the machine: `just check` green, every acceptance criterion checked against what was built, and the code-review skill run over the branch with its findings fixed or reported. Then push and open a PR for Jeff to review that closes the ticket with a Conventional Commits title (`fix: ...`), and wait for its checks with `gh pr checks <pr> --watch`; on "no checks reported", run it again. A job still queued after five minutes has a stuck runner: recreate it as the handbook's `infrastructure.md` says, then watch again. Checks red: fix, push, watch again. Checks green: stop and report the PR with its full URL, so Jeff can click straight to it. Merging is Jeff's, or an agent's on his chat instruction naming the PR. Under `/implement-spec`, a ticket ends pushed on its own branch and merged into the integration branch; the PR, the code-review skill and the checks run once, on the integration branch.
- Renovate merges its own grouped non-major pull request once CI is green.
- Coding standards: `CODING_STANDARDS.md`, read when reviewing a diff. Test rules: `tests/CLAUDE.md`.

## Running it

Set up once with `just sync` and `just install-hooks`. `just check` is the gate. The CLI always runs as `uv run vox <cmd>`; `uv run vox --help` lists the commands. The protocol's JSON Schemas in `schemas/` are generated: after changing a reply model run `just schemas`; the gate fails on drift. Add an operation with `@operation` in `vox.daemon` (see `docs/protocol.md`).

## Releasing

release-please turns Conventional Commits on main into a release PR; merging it tags the release, and `publish-pypi.yml` publishes it to PyPI as `vox-core` (the import package and CLI are `vox`). The release PR is opened with `GITHUB_TOKEN`, so its checks never start: close and reopen it as a user, then merge. Before merging it, Jeff runs `scripts/live-checks.sh` on the Mac: the spec's checks that CI can't make (hotkeys, paste, speech, harnesses, terminal focus, `just bench-bars` on the M5 Max). It records each result in the gitignored `live-check-results.env`; every fail becomes a ticket before the release. Versions are semver (`1.0.0-alpha.1`, never `1.0.0a1`). To force a version, set `"release-as"` in `release-please-config.json`, and remove it once that tag exists. See the handbook's `python-standard.md`, "Releasing with release-please".

## Agent skills

### Issue tracker

GitHub Issues on `jeffrichley/vox`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical roles under their default names. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the root, created lazily. See `docs/agents/domain.md`.

## Overrides of the handbook

- Public repo: CI runs on GitHub-hosted runners (handbook `infrastructure.md`). Dependencies are kept current by the central Renovate run (`renovate.json`); Dependabot is off.
