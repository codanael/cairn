"""AC1: every image we build uses a Red Hat hardened base image."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWED_FILE = ROOT / "ci" / "allowed-base-images.txt"
SKIP_DIRS = {".git", ".factory", "node_modules", ".venv"}
FROM_RE = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", re.I)
ARG_RE = re.compile(r"^\s*ARG\s+(\w+)(?:=(\S*))?", re.I)


def allowed_prefixes() -> list[str]:
    lines = ALLOWED_FILE.read_text().splitlines()
    return [x.strip() for x in lines if x.strip() and not x.startswith("#")]


def violations(text: str, prefixes: list[str]) -> list[tuple[int, str]]:
    """Return (line, image) for each FROM outside the allowed prefixes."""
    args: dict[str, str] = {}
    stages: set[str] = set()
    bad: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), 1):
        arg = ARG_RE.match(line)
        if arg and arg.group(2) is not None:
            args[arg.group(1)] = arg.group(2).strip("\"'")
        match = FROM_RE.match(line)
        if not match:
            continue
        image = re.sub(
            r"\$\{?(\w+)\}?", lambda m: args.get(m.group(1), m.group(0)), match.group(1)
        )
        if image.lower() != "scratch" and image not in stages:
            if not image.startswith(tuple(prefixes)):
                bad.append((number, image))
        if match.group(2):
            stages.add(match.group(2))
    return bad


def test_ac1_hardened_base_accepted() -> None:
    text = "FROM images.redhat.com/hummingbird/python:3.14 AS build\nFROM build\n"
    assert violations(text, allowed_prefixes()) == []


def test_ac1_other_base_rejected() -> None:
    text = "FROM docker.io/library/python:3.14\n"
    assert violations(text, allowed_prefixes()) == [(1, "docker.io/library/python:3.14")]


def test_ac1_build_argument_resolved() -> None:
    good = "ARG B=quay.io/hummingbird/python:3.14\nFROM ${B}\n"
    bad = "ARG B=docker.io/library/python\nFROM $B\n"
    assert violations(good, allowed_prefixes()) == []
    assert violations(bad, allowed_prefixes()) == [(2, "docker.io/library/python")]


def test_ac1_repository_images_use_hardened_bases() -> None:
    prefixes = allowed_prefixes()
    assert prefixes
    found: list[str] = []
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT)
        if SKIP_DIRS & set(rel.parts) or not path.is_file():
            continue
        if path.name.startswith(("Dockerfile", "Containerfile")) or path.suffix in {
            ".dockerfile",
            ".containerfile",
        }:
            found += [f"{rel}:{n} {i}" for n, i in violations(path.read_text(), prefixes)]
    assert found == []
