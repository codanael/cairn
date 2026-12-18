"""The e2e CI job (ci/e2e): its browser image must speak the same Playwright protocol as the playwright package."""

import os
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _minor(version: str) -> str:
    return ".".join(version.split(".")[:2])


def test_e2e_script_is_executable_and_runs_the_e2e_tests() -> None:
    script = ROOT / "ci" / "e2e"
    assert os.access(script, os.X_OK)
    text = script.read_text()
    assert "tests/test_e2e_ui.py" in text
    assert "CAIRN_E2E_WS" in text


def test_browser_image_and_playwright_package_have_the_same_major_minor_version() -> None:
    text = (ROOT / "ci" / "e2e").read_text()
    # One string holds the version and the digest, so Renovate updates both (ADR 0056); the script reads the version.
    image = r"mcr\.microsoft\.com/playwright:v(\S+)-noble@sha256:[0-9a-f]{64}"
    pinned = re.search(rf'^DEFAULT_PLAYWRIGHT_IMAGE="{image}"$', text, re.M)
    assert pinned, "ci/e2e must pin the browser image by version and digest"
    assert 'PLAYWRIGHT_VERSION="${BASH_REMATCH[1]}"' in text, "the playwright npm package must follow the image"
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    package = next(p for p in lock["package"] if p["name"] == "playwright")
    assert _minor(pinned.group(1)) == _minor(package["version"]), (
        f"ci/e2e uses Playwright {pinned.group(1)}, uv.lock has {package['version']}: "
        "the browser server and the client must have the same major.minor version"
    )


def test_ci_e2e_runs_in_parallel_and_only_one_place_builds_the_ui() -> None:
    script = (ROOT / "ci" / "e2e").read_text()
    assert "-n auto" in script and "--dist loadgroup" in script, "ci/e2e must run pytest with -n auto --dist loadgroup"
    builders = {f.name for f in (ROOT / "tests").glob("test_e2e_*.py") if '"npm", "run", "build"' in f.read_text()}
    builders -= {Path(__file__).name}
    assert builders == {"test_e2e_ui.py"}, "use `built_ui = test_e2e_ui.built_ui`: it builds the UI once per run"
