"""Rules of AGENTS.md and docs/testing.md, checked on the code instead of trusted to prose.

Each check fails with a message that says what to do instead: the agent that breaks a rule reads only that message.
"""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "cairn"
TESTS = ROOT / "tests"
# A module is a package under cairn (AGENTS.md, "Modules have hard boundaries"). Top-level files such as app.py or
# demo_showcase.py put the modules together and may import any part of them.
MODULES = sorted(p.parent.name for p in PACKAGE.glob("*/__init__.py"))


def _imported(tree: ast.AST, package: str) -> Iterator[tuple[int, str]]:
    """Every dotted name that `tree` imports, with its line. `package` resolves relative imports."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")[: len(package.split(".")) - node.level + 1]
                base = ".".join([*parts, base] if base else parts)
            for alias in node.names:
                yield node.lineno, f"{base}.{alias.name}" if base else alias.name


def _boundary_breaks(path: Path, source: str) -> list[str]:
    own = path.relative_to(PACKAGE).parts[0]
    package = ".".join(("cairn", *path.relative_to(PACKAGE).parent.parts))
    breaks = []
    for line, name in _imported(ast.parse(source), package):
        parts = name.split(".")
        if len(parts) < 3 or parts[0] != "cairn" or parts[1] not in MODULES or parts[1] == own:
            continue
        if parts[2] != "api":
            where = f"{path.relative_to(ROOT)}:{line}"
            breaks.append(f"{where} imports {name}: import cairn.{parts[1]}.api instead, and add what you need there")
    return breaks


def test_the_modules_are_found() -> None:
    assert {"cmdb", "recon", "vuln", "party"} <= set(MODULES)


def test_a_module_imports_only_the_api_of_another_module() -> None:
    """AGENTS.md: import only another module's `api`, never its internals, so a module can move to its own service."""
    breaks = [
        found
        for path in sorted(PACKAGE.glob("*/**/*.py"))
        if path.relative_to(PACKAGE).parts[0] in MODULES
        for found in _boundary_breaks(path, path.read_text())
    ]
    assert not breaks, "\n".join(breaks)


def test_the_boundary_check_finds_every_form_of_import() -> None:
    path = PACKAGE / "recon" / "example.py"
    source = "\n".join(
        (
            "import cairn.cmdb.store",
            "from cairn.cmdb import store",
            "from cairn.cmdb.store import read",
            "from ..cmdb import store",
            "def later():",
            "    from cairn.vuln.feeds import load",
        )
    )
    assert len(_boundary_breaks(path, source)) == 5
    allowed = "\n".join(
        (
            "from cairn.cmdb import api",
            "from cairn.cmdb.api import read",
            "import cairn.party.api",
            "from cairn.recon import store",
            "from . import store",
            "from cairn import db, config",
        )
    )
    assert _boundary_breaks(path, allowed) == []


# docs/testing.md, section 1. The conftest patches the attributes of the modules `migrate` and `demo`: a name imported
# from them skips the fast copy of the template database.
SLOW_IMPORT = re.compile(r"^\s*from cairn\.(migrate|demo) import ", re.M)
TEMPLATES = re.compile(r"\bcairn_(migrated|large)\b")


def _test_files() -> list[Path]:
    return sorted(p for p in TESTS.rglob("*.py") if p.name not in ("conftest.py", Path(__file__).name))


def test_tests_call_migrate_and_demo_through_the_module() -> None:
    found = [
        f"{path.relative_to(ROOT)}: write `from cairn import {match.group(1)}` and call `{match.group(1)}.<name>(...)`,"
        " or the test skips the fast template copy (docs/testing.md, section 1)"
        for path in _test_files()
        for match in SLOW_IMPORT.finditer(path.read_text())
    ]
    assert not found, "\n".join(found)


def test_no_test_names_a_template_database() -> None:
    found = [
        f"{path.relative_to(ROOT)}: cairn_{match.group(1)} is a template database of tests/conftest.py;"
        " choose another name (docs/testing.md, section 1)"
        for path in _test_files()
        for match in TEMPLATES.finditer(path.read_text())
    ]
    assert not found, "\n".join(found)


def test_the_testing_rule_patterns_find_what_they_guard() -> None:
    assert SLOW_IMPORT.search("from cairn.migrate import migrate")
    assert SLOW_IMPORT.search("    from cairn.demo import load")
    assert not SLOW_IMPORT.search("from cairn import demo, migrate")
    assert TEMPLATES.search('create database "cairn_large"')
    assert not TEMPLATES.search("cairn_migrated_copy")


# AGENTS.md: a finished OpenSpec change is archived in the pull request that finishes it. Otherwise
# `openspec/changes/` reads as work in progress, and `openspec/specs/` misses what was built.
CHANGES = ROOT / "openspec" / "changes"
OPEN_TASK = re.compile(r"^\s*- \[ \]", re.M)
DONE_TASK = re.compile(r"^\s*- \[[xX]\]", re.M)


def _finished(tasks: str) -> bool:
    return bool(DONE_TASK.search(tasks)) and not OPEN_TASK.search(tasks)


@pytest.mark.reads_docs
def test_a_finished_openspec_change_is_archived() -> None:
    found = [
        f"openspec/changes/{path.parent.name}: every task is done; run `openspec archive -y {path.parent.name}`"
        " in this pull request, so its specs join openspec/specs/"
        for path in sorted(CHANGES.glob("*/tasks.md"))
        if path.parent.name != "archive" and _finished(path.read_text())
    ]
    assert not found, "\n".join(found)


def test_the_archive_check_reads_the_tasks() -> None:
    assert _finished("- [x] 1.1 Add the table\n- [X] 1.2 Test it\n")
    assert not _finished("- [x] 1.1 Add the table\n- [ ] 1.2 Test it\n")
    assert not _finished("## 1. Tasks\n\nNothing yet.\n")


# A Print button may wait until the page has loaded before it calls window.print() (the item page does, UX plan U11).
# A test that reads its print counter at once then fails when the page is slow (test_e2e_graph failed so in CI).
READS_PRINT_AT_ONCE = re.compile(r"assert page\.evaluate\(\"\(\) => window\.\w*print\w*")


def test_e2e_tests_wait_for_the_print_call() -> None:
    found = [
        f'{path.relative_to(ROOT)}: write `page.wait_for_function("() => window.<counter> === 1")`,'
        " because Print may wait until the page has loaded"
        for path in _test_files()
        for _ in READS_PRINT_AT_ONCE.finditer(path.read_text())
    ]
    assert not found, "\n".join(found)


def test_the_print_rule_pattern_finds_what_it_guards() -> None:
    assert READS_PRINT_AT_ONCE.search('assert page.evaluate("() => window.printed") == 1')
    assert READS_PRINT_AT_ONCE.search('assert page.evaluate("() => window.__printed") == 1')
    assert not READS_PRINT_AT_ONCE.search('page.wait_for_function("() => window.printed === 1")')


# Review of U14: an e2e helper waited for "the heading is no longer Home", then read the page once. The heading of the
# page before, or of a page still without its data, passes that wait, and the read raced the page (the order of the
# CVE page). Wait for the heading of the page itself, and for a part that shows its data.
WAITS_FOR_A_HEADING_TO_GO = re.compile(r"(?:h1|heading)[^\n]*\.not_to_have_text\(")


def test_e2e_tests_wait_for_the_page_itself() -> None:
    found = [
        f"{path.relative_to(ROOT)}:{path.read_text()[: m.start()].count(chr(10)) + 1}: wait for the heading of the page"
        ' itself (`expect(page.get_by_role("heading", level=1, name=...)).to_be_visible()`) and for a part that'
        " shows its data, not for a heading that is no longer another one"
        for path in _test_files()
        for m in WAITS_FOR_A_HEADING_TO_GO.finditer(path.read_text())
    ]
    assert not found, "\n".join(found)


def test_the_page_wait_rule_pattern_finds_what_it_guards() -> None:
    assert WAITS_FOR_A_HEADING_TO_GO.search('expect(page.locator("main header h1")).not_to_have_text("Home")')
    assert WAITS_FOR_A_HEADING_TO_GO.search('expect(page.get_by_role("heading", level=1)).not_to_have_text("Home")')
    assert not WAITS_FOR_A_HEADING_TO_GO.search('expect(page.get_by_role("heading", name="Feeds")).to_be_visible()')
    assert not WAITS_FOR_A_HEADING_TO_GO.search('expect(page.locator("#count")).not_to_have_text("0")')


# In CI the e2e browser runs remotely, so a download has no local path: Download.path() raises there and passes on
# a laptop (test_e2e_security_triage failed so in CI). Download.save_as(<tmp_path file>) works in both.
DOWNLOAD_PATH = re.compile(r"\bdownload\.path\(\)|\.value\.path\(\)")


def test_e2e_tests_save_downloads_with_save_as() -> None:
    found = [
        f"{path.relative_to(ROOT)}: write `download.save_as(tmp_path / name)` and read that file,"
        " because the CI browser runs remotely and a download has no local path there"
        for path in _test_files()
        for _ in DOWNLOAD_PATH.finditer(path.read_text())
    ]
    assert not found, "\n".join(found)


def test_the_download_rule_pattern_finds_what_it_guards() -> None:
    assert DOWNLOAD_PATH.search("path = download.path()")
    assert DOWNLOAD_PATH.search("p = info.value.path()")
    assert not DOWNLOAD_PATH.search("download.save_as(saved)")


# A time read when the module loads is old by the time a test runs in a long suite: test_admin_pages built a job
# "alive two minutes ago" from such a time and saw it late in the full run. Read the time inside the test.
# A day read so is wrong after midnight (test_product_models built its dates from one), so `date.today()` and
# `time.time()` count too.
MODULE_NOW = re.compile(r"^[A-Za-z_][A-Za-z0-9_]* *(?::[^=]+)?= *[\w.]*\b(?:now|today|time\.time)\(", re.M)


# A fixed point (TODAY and NOW) that only builds data around itself, days away from it, never compared with a clock read
# later to the minute: crossing midnight in a run does not change what its tests see.
MODULE_NOW_ALLOWED = {"test_filter_engine.py"}


def test_tests_read_the_time_inside_the_test() -> None:
    found = [
        f"{path.relative_to(ROOT)}: `{match.group(0)}…` reads the time when the module loads;"
        " read it inside the test (or a function), so it is fresh when the test runs"
        for path in _test_files()
        if path.name not in MODULE_NOW_ALLOWED
        for match in MODULE_NOW.finditer(path.read_text())
    ]
    assert not found, "\n".join(found)


def test_the_time_rule_pattern_finds_what_it_guards() -> None:
    assert MODULE_NOW.search("NOW = datetime.now(UTC)")
    assert MODULE_NOW.search("TODAY: datetime = dt.datetime.now(UTC)")
    assert MODULE_NOW.search("TODAY = date.today()")
    assert MODULE_NOW.search("TODAY = datetime.date.today()")
    assert MODULE_NOW.search("START = time.time()")
    assert not MODULE_NOW.search("    now = datetime.now(UTC)")
    assert not MODULE_NOW.search("    today = date.today()")
    assert not MODULE_NOW.search("NOON = datetime.time(12, 0)")
