"""ADR 0023: UI pages load on first use, so the first download stays under the size budget."""

import os
import re
import subprocess
from pathlib import Path

import pytest

from conftest import in_project_image

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
ROUTES = UI / "src" / "app" / "app.routes.ts"
# The pages of the first download: the item list, the item page, the sign-in pages and "Page not found".
START_PAGES = {"CiList", "CiDetail", "SignInPage", "NotFound"}
BUDGET_KB = 500.0  # the warning budget of ui/angular.json; we aim for about 450 kB (ADR 0023)
pytestmark = pytest.mark.xdist_group("ui")  # shares ui/node_modules with tests/test_ui_checks.py


def test_ac1_only_the_start_pages_are_in_the_first_download() -> None:
    routes = ROUTES.read_text()
    eager = set(re.findall(r"\bcomponent:\s*(\w+)", routes))
    assert eager <= START_PAGES, (
        f"load these pages on first use (loadComponent), see ADR 0023: {sorted(eager - START_PAGES)}"
    )
    lazy = re.findall(r"loadComponent:", routes)
    assert len(lazy) >= 20, "the other pages are loaded on first use"


def test_ac2_routes_do_not_import_page_files() -> None:
    """A static import of a page file brings the whole page back into the first download."""
    imports = re.findall(r"^import\s*\{[^}]*\}\s*from\s*'\./([\w-]+)';", ROUTES.read_text(), re.M)
    pages = {"access-page", "api-log", "jobs", "locations", "rights-page", "csv-import", "ci-form", "data-model"}
    assert not pages & set(imports), "import guards from small files, not from page files"


def test_ac3_first_download_stays_under_the_budget(tmp_path: Path) -> None:
    deps = os.environ.get("UI_DEPS")
    if not in_project_image() or not deps:
        pytest.skip("the Angular build runs in the project check image (make check)")
    link = UI / "node_modules"
    made = not (link.exists() or link.is_symlink())
    if made:
        link.symlink_to(deps)
    try:
        env = {
            **os.environ,
            "HOME": os.environ.get("HOME", "."),
            "CI": "1",
            "NG_CLI_ANALYTICS": "false",
            "NO_COLOR": "1",
        }
        done = subprocess.run(
            ["npm", "run", "build", "--", "--output-path", str(tmp_path / "ui")],
            cwd=UI,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        if made:
            link.unlink()
    out = done.stdout + done.stderr
    assert done.returncode == 0, f"npm run build failed:\n{out[-4000:]}"
    assert "exceeded maximum budget" not in out, out[-4000:]
    total = re.search(r"Initial total\s*\|\s*([\d.]+)\s*(kB|MB)", out)
    assert total, out[-4000:]
    size = float(total.group(1)) * (1000 if total.group(2) == "MB" else 1)
    assert size <= BUDGET_KB, f"the first download is {size} kB: load more pages on first use (ADR 0023)"
