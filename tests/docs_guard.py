"""A test that reads a document must carry `@pytest.mark.reads_docs`.

When a pull request changes only documents, CI runs the lint and the tests marked `reads_docs` (ci/changed_scope.py,
docs/testing.md). A test that reads `docs/`, `openspec/` or a Markdown file at the root, without the mark, would be
skipped there. This plugin watches `open`, directory listing, `glob` and process start while each test runs, in
every full run, and fails the test that reads a document without the mark.
"""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ci"))
from changed_scope import is_document  # noqa: E402

MARK = "reads_docs"
_current: pytest.Item | pytest.Collector | None = None
_found: dict[str, list[str]] = {}


def read_document(value: object) -> str | None:
    """The path, when `value` (an argument of a watched call) names a document of this repository."""
    if not isinstance(value, str | bytes | os.PathLike) or isinstance(value, int):
        return None
    path = os.path.abspath(os.fsdecode(value))
    if path != str(ROOT) and not path.startswith(f"{ROOT}{os.sep}"):
        return None
    return path if is_document(os.path.relpath(path, ROOT)) else None


def watch(event: str, args: tuple[object, ...]) -> None:
    if _current is None or event not in {"open", "os.listdir", "os.scandir", "glob.glob", "subprocess.Popen"}:
        return
    # Popen: (executable, argv, cwd, env). A relative argument counts from the working directory of the process.
    values = [str(a) for a in args[1]] if event == "subprocess.Popen" and isinstance(args[1], list) else args[:1]
    for value in values:
        if event == "subprocess.Popen" and args[2]:
            value = os.path.join(str(args[2]), str(value))
        path = read_document(value)
        if path and not (isinstance(_current, pytest.Item) and _current.get_closest_marker(MARK)):
            _found.setdefault(_current.nodeid, []).append(f"{event} {os.path.relpath(path, ROOT)}")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", f"{MARK}: reads docs/, openspec/ or a root Markdown file (runs on a documents-only change)"
    )
    sys.addaudithook(watch)


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector: pytest.Collector) -> object:
    """A document read when a test file is imported feeds its tests: the whole file needs the mark."""
    global _current
    _current = collector if isinstance(collector, pytest.Module) else None
    try:
        report = yield
    finally:
        _current = None
    paths = _found.pop(collector.nodeid, [])
    if paths and report.passed and collector.get_closest_marker(MARK) is None:
        report.outcome = "failed"
        report.longrepr = message(paths, "file (put `pytestmark = pytest.mark.reads_docs` at its top)")
    return report


def message(paths: list[str], what: str) -> str:
    return (
        f"This {what} reads a document ({', '.join(sorted(set(paths))[:3])}) without @pytest.mark.{MARK}. "
        "The mark makes it run when a pull request changes only documents. Add it, or stop reading the document."
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None) -> object:
    global _current
    _current = item
    try:
        return (yield)
    finally:
        _current = None


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> object:
    report = yield
    paths = _found.pop(item.nodeid, []) if call.when == "teardown" else []
    if paths and report.passed:
        report.outcome = "failed"
        report.longrepr = message(paths, "test")
    return report
