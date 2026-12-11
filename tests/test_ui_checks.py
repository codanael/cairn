"""Intent #25: the Angular UI is checked by `make check` (lint, unit tests, build)."""

import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import in_project_image

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
GENERATED = ("app", "api")  # the generated API client holds every operation; the app only imports the read ones
# ui/node_modules, ui/dist and the generated client are shared: one xdist worker runs the UI tests (make test).
pytestmark = pytest.mark.xdist_group("ui")

SOURCES = [p for p in (UI / "src").rglob("*") if p.is_file() and p.relative_to(UI / "src").parts[:2] != GENERATED]


def test_ac12_check_image_has_the_same_npm_packages_as_the_ui() -> None:
    for name in ("package.json", "package-lock.json"):
        assert (ROOT / "ci" / f"ui-{name}").read_text() == (UI / name).read_text(), (
            f"ci/ui-{name} must be a copy of ui/{name}: run `cp ui/{name} ci/ui-{name}`"
        )


def test_ac12_node_is_in_the_check_image_and_the_hardened_node_image_builds_the_ui() -> None:
    check = (ROOT / "ci" / "Dockerfile").read_text()
    assert re.search(r"^FROM registry\.access\.redhat\.com/hi/nodejs:\S+ AS node", check, re.M)
    assert "npm ci" in check and "UI_DEPS" in check
    image = (ROOT / "deploy" / "Dockerfile").read_text()
    assert "npm run build" in image


def test_ac20_ui_writes_go_through_the_api_service_only() -> None:
    """The owner asked for editing in the UI (it was read-only before): writes stay in one reviewed place."""
    assert SOURCES, "no UI sources found"
    write_ops = r"createCi|updateCi|deleteCi|createRelationship|deleteRelationship|client"
    imports_writes = re.compile(r"import\s*\{([^}]*)\}\s*from\s*'\./api(?:/[^']*)?'", re.S)
    raw_calls = re.compile(r"\bfetch\s*\(|\bclient\s*\.\s*(post|put|patch|delete|request)\s*[<(]|XMLHttpRequest")
    for path in SOURCES:
        if path.suffix != ".ts" or path.name.endswith(".spec.ts"):
            continue
        text = path.read_text()
        assert not raw_calls.search(text), path
        if path.name == "api.service.ts":
            continue
        for names in imports_writes.findall(text):
            assert not re.search(rf"\b({write_ops})\b", names), f"{path} imports a write operation of the API"


def test_ac11_ui_does_not_load_anything_from_outside() -> None:
    external = re.compile(r"(?:src|href)=\"https?://|url\(\s*['\"]?https?://|@import\s+url", re.I)
    for path in SOURCES:
        if path.suffix in {".ts", ".html", ".css"}:
            assert not external.search(path.read_text()), path


@pytest.fixture
def ui_dependencies() -> Iterator[None]:
    """Link the packages installed in the check image, which has no network, into ui/node_modules."""
    deps = os.environ.get("UI_DEPS")
    if not in_project_image() or not deps:
        pytest.skip("the Angular checks run in the project check image (make check)")
    link = UI / "node_modules"
    if link.exists() or link.is_symlink():
        yield
        return
    link.symlink_to(deps)
    try:
        yield
    finally:
        link.unlink()


def npm(*args: str) -> None:
    env = {**os.environ, "HOME": os.environ.get("HOME", "."), "CI": "1", "NG_CLI_ANALYTICS": "false", "NO_COLOR": "1"}
    done = subprocess.run(["npm", *args], cwd=UI, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, f"npm {' '.join(args)} failed:\n{done.stdout[-4000:]}\n{done.stderr[-2000:]}"


def test_ac12_angular_lint_passes(ui_dependencies: None) -> None:
    npm("run", "lint")


def test_ac12_angular_unit_tests_pass(ui_dependencies: None) -> None:
    npm("test")


def test_ac12_angular_build_passes_and_is_served_from_the_ui_path(ui_dependencies: None) -> None:
    npm("run", "build")
    index = (UI / "dist" / "ui" / "browser" / "index.html").read_text()
    assert '<base href="/ui/">' in index
    assert not re.search(r"https?://", index.replace("http://www.w3.org", ""))
    shutil.rmtree(UI / "dist", ignore_errors=True)


def test_ac12_generated_api_client_matches_openapi_json(ui_dependencies: None) -> None:
    api = UI / "src" / "app" / "api"
    before = {p: p.read_bytes() for p in api.rglob("*") if p.is_file()}
    try:
        npm("run", "api:generate")
        after = {p: p.read_bytes() for p in api.rglob("*") if p.is_file()}
        assert after == before, "the API changed: run `npm run api:generate` in ui/ and commit the result"
    finally:
        for p, data in before.items():
            p.write_bytes(data)
