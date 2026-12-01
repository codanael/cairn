"""Generate the OpenAPI document: `python -m cairn.openapi [--write]`.

Without `--write` the document goes to stdout; with it, `openapi.json` at the repository root is rewritten.
A test fails when the committed file differs from the generated one.
"""

import json
import sys
from pathlib import Path

from cairn.app import create_app

COMMITTED = Path(__file__).resolve().parents[2] / "openapi.json"


def generate() -> str:
    """The OpenAPI document of the current code, formatted the way it is committed."""
    return json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n"


def main() -> int:
    if "--write" in sys.argv[1:]:
        COMMITTED.write_text(generate(), encoding="utf-8")
    else:
        sys.stdout.write(generate())
    return 0


if __name__ == "__main__":
    sys.exit(main())
