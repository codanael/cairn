"""Intent #2: all images are built on Red Hat hardened images."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ci"))
import check_base_images as c  # noqa: E402

P = ["images.redhat.com/"]


def check(tmp_path: Path, text: str) -> list[str]:
    f = tmp_path / "Dockerfile"
    f.write_text(text)
    return c.violations(f, P)


def test_ac1_approved_base_accepted(tmp_path: Path) -> None:
    assert check(tmp_path, "FROM images.redhat.com/hummingbird/python:3.14\n") == []


def test_ac1_other_base_rejected(tmp_path: Path) -> None:
    assert len(check(tmp_path, "FROM docker.io/library/python:3.14\n")) == 1
    assert len(check(tmp_path, "FROM ${BASE}\n")) == 1


def test_ac1_stage_alias_and_scratch_accepted(tmp_path: Path) -> None:
    text = "FROM images.redhat.com/x AS build\nFROM build\nFROM scratch\n"
    assert check(tmp_path, text) == []


def test_ac1_repository_dockerfiles_use_approved_bases() -> None:
    prefixes = c.approved_prefixes()
    assert [e for p in c.dockerfiles() for e in c.violations(p, prefixes)] == []
