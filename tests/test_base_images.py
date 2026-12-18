"""Intent #2: all images are built on Red Hat hardened images."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ci"))
import check_base_images as c  # noqa: E402
import pytest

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


@pytest.mark.reads_docs
def test_ac1_repository_dockerfiles_use_approved_bases() -> None:
    prefixes = c.approved_prefixes()
    assert [e for p in c.dockerfiles() for e in c.violations(p, prefixes)] == []


def test_ac1_only_the_top_level_lab_folder_is_outside_the_check(tmp_path: Path) -> None:
    # The images of lab/ are dev-only and never ship. A folder of the same name elsewhere is checked as before.
    for folder in ("ci", "lab/images/samba-ad", "deploy/lab", "src/lab"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "Dockerfile").write_text("FROM docker.io/library/python:3.14\n")
    (tmp_path / "ci" / "approved-base-images.txt").write_text("registry.access.redhat.com/hi/\n")
    scanned = c.dockerfiles(tmp_path)
    assert [str(p.relative_to(tmp_path)) for p in scanned] == [
        "ci/Dockerfile",
        "deploy/lab/Dockerfile",
        "src/lab/Dockerfile",
    ]
    assert all(c.violations(p, c.approved_prefixes(tmp_path)) for p in scanned)
