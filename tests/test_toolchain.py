"""Intent #6: the Python toolchain and the project check image."""

import importlib.util
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())


def run(*args: str) -> subprocess.CompletedProcess[str]:
    if importlib.util.find_spec(args[0]) is None:
        if in_project_image():
            pytest.fail(f"{args[0]} is missing from the project check image")
        pytest.skip(f"{args[0]} not installed (the project check image has it)")
    return subprocess.run([sys.executable, "-m", *args], cwd=ROOT, capture_output=True, text=True, check=False)


def test_ac1_ruff_check_passes() -> None:
    r = run("ruff", "check", "src", "tests", "ci")
    assert r.returncode == 0, r.stdout


def test_ac1_ruff_format_passes() -> None:
    r = run("ruff", "format", "--check", "src", "tests", "ci")
    assert r.returncode == 0, r.stdout


def test_ac1_mypy_strict_passes() -> None:
    r = run("mypy", "--strict")
    assert r.returncode == 0, r.stdout
    assert PYPROJECT["tool"]["mypy"]["strict"] is True


def test_ac1_cairn_package_importable() -> None:
    assert (ROOT / "src" / "cairn" / "__init__.py").is_file()
    assert (ROOT / "src" / "cairn" / "py.typed").is_file()


def test_ac2_throwaway_postgresql_18(postgres: Postgres) -> None:
    assert postgres.psql("show server_version_num").startswith("18")


def test_ac2_postgresql_needs_no_network(postgres: Postgres) -> None:
    assert postgres.psql("show listen_addresses") == ""
    assert postgres.psql("select 1") == "1"


def test_ac3_dockerfile_uses_approved_base_and_lock() -> None:
    text = (ROOT / "ci" / "Dockerfile").read_text()
    froms = re.findall(r"^FROM\s+(\S+)", text, re.M)
    assert froms
    assert all(f.startswith("registry.access.redhat.com/hi/") or f in {"build", "pg"} for f in froms)
    assert "--require-hashes" in text


def test_ac3_every_tool_is_pinned_in_lock_files() -> None:
    dev = PYPROJECT["dependency-groups"]["dev"]
    assert dev
    assert all("==" in d for d in dev)
    assert (ROOT / "uv.lock").is_file()
    req = (ROOT / "ci" / "requirements.txt").read_text()
    for d in dev:
        name, version = d.split("==")
        assert re.search(rf"^{re.escape(name)}=={re.escape(version)} ", req, re.M | re.I), d
    assert "--hash=sha256:" in req


@pytest.mark.reads_docs
def test_ac4_every_locked_package_is_in_dependencies_doc() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    doc = (ROOT / "docs" / "dependencies.md").read_text().lower()
    missing = [p["name"] for p in lock["package"] if p["name"] != "cairn" and f"| {p['name'].lower()} |" not in doc]
    assert missing == []


@pytest.mark.reads_docs
def test_ac5_change_states_the_wiring_for_the_owner() -> None:
    proposal = ROOT / "openspec" / "changes" / "intent-6-python-toolchain-and-project-check-image" / "proposal.md"
    archived = list((ROOT / "openspec" / "changes" / "archive").glob("*intent-6-*/proposal.md"))
    text = (proposal if proposal.exists() else archived[0]).read_text()
    assert "FACTORY_DOCKERFILE" in text
    assert "FACTORY_CHECK_TARGETS" in text
    assert "typecheck" in text
