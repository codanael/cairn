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
    pinned = re.search(r"^PLAYWRIGHT_VERSION=(\S+)$", text, re.M)
    assert pinned, "ci/e2e must pin PLAYWRIGHT_VERSION"
    assert "playwright:v${PLAYWRIGHT_VERSION}-" in text, "the browser image tag must use PLAYWRIGHT_VERSION"
    assert re.search(r"@sha256:[0-9a-f]{64}", text), "the default browser image must be pinned by digest"
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    package = next(p for p in lock["package"] if p["name"] == "playwright")
    assert _minor(pinned.group(1)) == _minor(package["version"]), (
        f"ci/e2e uses Playwright {pinned.group(1)}, uv.lock has {package['version']}: "
        "the browser server and the client must have the same major.minor version"
    )
