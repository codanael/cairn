"""Every end-to-end test runs in an xdist group, so the tests of a file stay on one worker.

The tests of a tests/test_e2e_*.py file share module fixtures (a database, a browser session) and many read what an
earlier test of the file changed. With `--dist loadgroup` a test with no group goes to any worker, which builds its own
copy of the fixtures, and the test fails there ("source not found"). tests/conftest.py gives each such test the group
of its file; this test collects the end-to-end files and checks that every test has a group.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).parent

# Collects the files given and prints, as JSON, the xdist groups of each test, the way pytest-xdist reads them.
COLLECT = """
import json, sys
import pytest

class Groups:
    def __init__(self):
        self.found = {}

    def pytest_collection_finish(self, session):
        for item in session.items:
            marks = item.iter_markers("xdist_group")
            self.found[item.nodeid] = [m.args[0] if m.args else m.kwargs.get("name") for m in marks]

groups = Groups()
options = ["--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:xdist"]
code = pytest.main([*options, *sys.argv[1:]], plugins=[groups])
print("GROUPS " + json.dumps(groups.found))
sys.exit(int(code))
"""


def test_every_e2e_test_has_an_xdist_group() -> None:
    files = sorted(str(p.relative_to(TESTS.parent)) for p in TESTS.glob("test_e2e_*.py"))
    assert files
    done = subprocess.run(
        [sys.executable, "-c", COLLECT, *files],
        cwd=TESTS.parent,
        env={k: v for k, v in os.environ.items() if k != "CAIRN_TEST_SHARD"},  # all e2e tests, not one shard
        capture_output=True,
        text=True,
        check=False,
    )
    line = next((x for x in done.stdout.splitlines() if x.startswith("GROUPS ")), None)
    assert line is not None, done.stdout + done.stderr
    found: dict[str, list[str]] = json.loads(line.removeprefix("GROUPS "))
    if not found:
        pytest.skip("the end-to-end files are skipped here (no Playwright or no database driver)")
    missing = sorted(node for node, groups in found.items() if not groups)
    assert not missing, (
        "These end-to-end tests have no xdist group; tests/conftest.py pytest_collection_modifyitems must give each "
        f"test of a tests/test_e2e_*.py file the group of its file (pytest.mark.xdist_group(item.path.stem)): {missing}"
    )
