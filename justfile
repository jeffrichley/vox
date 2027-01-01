# Windows uses PowerShell, Unix-like systems use sh
set windows-shell := ["pwsh.exe", "-NoLogo", "-Command"]
set shell := ["sh", "-cu"]

# `just check` is the gate. People, agents and CI run this one recipe, in this order,
# and each step fails the whole. The workflow names no tool this file does not, which is
# what makes green here mean green in CI.
check: lint format-check typecheck vulture schemas-check test

# The auto-fixing half of the gate.
fix: lint-fix format

# One shared .venv at the repo root.
sync:
    uv sync --group dev

# --- The gate's steps ------------------------------------------------------

lint:
    uv run ruff check

lint-fix:
    uv run ruff check --fix

format:
    uv run ruff format

format-check:
    uv run ruff format --check

typecheck:
    uv run mypy

vulture:
    uv run vulture

# The whole suite, with the coverage floor. A single file is `uv run pytest tests/x.py`,
# which measures nothing and so can never fail on the floor. Four workers, not `auto`:
# each builds its own session fixtures, and one per core swamps a big machine.
test:
    uv run pytest -q -n 4 --cov --cov-report=term

# Regenerate the protocol's JSON Schemas from the code.
schemas:
    uv run python -m vox.schemas

# Fail when the checked-in schemas differ from the code's.
schemas-check:
    uv run python -m vox.schemas --check

# --- Not the gate -----------------------------------------------------------------

# The suite five times over, shuffled, to find flakes before a run does.
stress count="5":
    uv run pytest -q -n 4 --count={{count}} --junitxml=stress-report.xml

# The commit hooks: the fast checks before a commit, the message convention on it.
install-hooks:
    uv run pre-commit install
    uv run pre-commit install --hook-type commit-msg

# Dictation latency: replays clips through the whole Daemon on the real models, timed from
# key release to paste. Downloads the models on first run. Not the gate: `just check`
# never loads a model. `clips` is a folder with a manifest.json (bench/clips is the
# synthetic set); `out` writes the result as JSON. Without `out`, the result goes to
# bench-result.json, or to the file a downloaded set names for itself (`bench-data`), so a
# run of one never replaces what `bench-bars` reads. Arguments are positional: `just bench <clips> <out>`.
bench clips="bench/clips" out="":
    uv run python -m bench run --clips {{clips}} {{ if out == "" { "" } else { "--out " + out } }}

# Larger, opt-in clip sets from LibriSpeech (CC BY 4.0, OpenSLR): each downloads its
# archive once into the gitignored .bench-cache/archives, checks its pinned sha256 and
# writes a seeded sample into .bench-cache/<set>. A second view, never the release gate.
# Run one with `just bench .bench-cache/<set>`; its result goes to bench-<set>-result.json.
# test-clean (330 MiB), silences kept:
bench-data:
    uv run python -m bench.dataset --set librispeech --archives .bench-cache/archives

# The same test-clean utterances with silences trimmed and joined, 10-40 s: no pause to cut at.
bench-data-unbroken:
    uv run python -m bench.dataset --set unbroken --archives .bench-cache/archives

# test-other (329 MiB): the corpus's harder half, more accented and noisier speakers.
bench-data-other:
    uv run python -m bench.dataset --set other --archives .bench-cache/archives

# Record the bench's 33 known-text lines into bench/clips (hold right Command, or Enter to
# start and stop); run again to carry on. Pick a mic with `just bench-record --mic MacBook`.
bench-record *args:
    uv run python -m bench.record {{args}}

# Fail when `head`'s p50 is over 25% slower than `base`'s (both from `just bench`).
bench-compare base head:
    uv run python -m bench compare {{base}} {{head}}

# The release gate: fail when a result misses the spec's absolute bars (run on the M5 Max).
bench-bars result="bench-result.json":
    uv run python -m bench bars {{result}}
