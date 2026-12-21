"""Generate the JSON Schemas for every reply from the code.

`just schemas` writes them to `schemas/`; `just schemas-check` (part of the gate) fails
when the checked-in files differ from what the code generates.
"""

import json
import sys
from pathlib import Path

from pydantic import BaseModel

import vox.daemon  # noqa: F401  # registers the built-in operations
from vox.daemon import OPERATIONS
from vox.protocol import ErrorReply, Request

SCHEMA_DIR = Path("schemas")


def generate() -> dict[str, str]:
    """File name to file text for every schema."""
    models: dict[str, type[BaseModel]] = {
        "request": Request,
        "error": ErrorReply,
        **{name: spec.reply for name, spec in OPERATIONS.items()},
        **{f"{name}_args": spec.args for name, spec in OPERATIONS.items() if spec.args},
    }
    return {
        f"{name}.json": json.dumps(model.model_json_schema(), indent=2) + "\n"
        for name, model in sorted(models.items())
    }


def drift(directory: Path) -> list[str]:
    """Names of schema files missing, stale or unexpected in `directory`."""
    expected = generate()
    found = {p.name for p in directory.glob("*.json")} if directory.is_dir() else set()
    stale = [
        name
        for name, text in expected.items()
        if not (directory / name).is_file() or (directory / name).read_text() != text
    ]
    return sorted({*stale, *(found - expected.keys())})


def main(argv: list[str]) -> int:
    """Write the schemas, or with `--check` report drift and exit 1."""
    if "--check" in argv:
        changed = drift(SCHEMA_DIR)
        if changed:
            print(f"Schemas out of date: {', '.join(changed)}. Run `just schemas`.")
            return 1
        return 0
    SCHEMA_DIR.mkdir(exist_ok=True)
    for stale in drift(SCHEMA_DIR):
        (SCHEMA_DIR / stale).unlink(missing_ok=True)
    for name, text in generate().items():
        (SCHEMA_DIR / name).write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
