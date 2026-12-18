"""Fail when a Dockerfile starts from a base image that is not approved."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "node_modules", ".venv"}
# Only the top-level folder lab/: its images are dev-only and never ship (openspec/changes/add-connector-lab/tasks.md).
# A folder named lab anywhere else is checked. tests/test_lab_scripts.py checks that the lab pins its images.
DEV_ONLY_DIR = "lab"
FROM_RE = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", re.I)


def approved_prefixes(root: Path = ROOT) -> list[str]:
    lines = (root / "ci" / "approved-base-images.txt").read_text().splitlines()
    return [x.strip() for x in lines if x.strip() and not x.startswith("#")]


def dockerfiles(root: Path = ROOT) -> list[Path]:
    found = [
        p
        for p in root.rglob("*")
        if p.is_file()
        and not SKIP_DIRS & set(p.relative_to(root).parts)
        and p.relative_to(root).parts[0] != DEV_ONLY_DIR
        and re.match(r"^(Dockerfile|Containerfile)(\..+)?$|\.(dockerfile|containerfile)$", p.name, re.I)
    ]
    return sorted(found)


def violations(path: Path, prefixes: list[str]) -> list[str]:
    stages: set[str] = set()
    errors: list[str] = []
    for no, line in enumerate(path.read_text().splitlines(), 1):
        m = FROM_RE.match(line)
        if not m:
            continue
        image, alias = m.group(1), m.group(2)
        if image.lower() != "scratch" and image not in stages and not image.startswith(tuple(prefixes)):
            errors.append(f"{path}:{no}: base image '{image}' is not an approved hardened image")
        if alias:
            stages.add(alias)
    return errors


def main() -> int:
    prefixes = approved_prefixes()
    errors = [e for p in dockerfiles() for e in violations(p, prefixes)]
    print("\n".join(errors))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
