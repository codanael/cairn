"""docs/operations.md tells the truth about the settings the code reads and the chart sets."""

import ast
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "operations.md").read_text(encoding="utf-8")
CHART = ROOT / "deploy" / "helm" / "cairn"
NAME = re.compile(r"(CAIRN|OTEL)_[A-Z0-9_]+")


def _section(title: str) -> str:
    return DOC.split(f"\n## {title}\n")[1].split("\n## ")[0]


def _names_of_the_code() -> set[str]:
    found: set[str] = set()
    for path in (ROOT / "src" / "cairn").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and NAME.fullmatch(node.value):
                found.add("CAIRN_SECRET_<NAME>" if node.value == "CAIRN_SECRET_" else node.value)
    return found


def _rows() -> dict[str, tuple[str, str]]:
    """Name -> (chart cell, secret cell) of the settings table."""
    rows: dict[str, tuple[str, str]] = {}
    for line in _section("Settings").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = (cells[3], cells[4])
    return rows


def test_every_setting_of_the_code_is_in_the_guide() -> None:
    missing = sorted(_names_of_the_code() - _rows().keys())
    assert not missing, f"add these settings to the table in docs/operations.md: {missing}"


def test_every_setting_of_the_guide_is_read_by_the_code() -> None:
    unknown = sorted(_rows().keys() - _names_of_the_code())
    assert not unknown, f"remove these from docs/operations.md, no code reads them: {unknown}"


def test_the_chart_column_is_true() -> None:
    values = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    templates = "\n".join(p.read_text(encoding="utf-8") for p in (CHART / "templates").iterdir() if p.is_file())
    for name, (chart, secret) in _rows().items():
        assert secret in {"yes", "no"}, f"{name}: the Secret column is `yes` or `no`"
        if chart.startswith("none"):
            if "fixes" not in chart:
                assert name not in templates, f"{name} is set by the chart: write its value in docs/operations.md"
            continue
        paths = re.findall(r"`([A-Za-z.]+)`", chart)
        assert paths, f"{name}: write the chart value in backticks, or `none` if the chart cannot set it"
        for path in paths:
            node = values
            for part in path.split("."):
                assert isinstance(node, dict) and part in node, f"{name}: `{path}` is not in values.yaml"
                node = node[part]
            assert f".Values.{path}" in templates, f"{name}: no template reads `{path}`: fix the guide or the chart"


def test_the_retention_table_names_real_schedules() -> None:
    migrations = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "cairn" / "migrations").glob("*.sql"))
    for name in re.findall(r"^\| `(\w+)` \| \d\d:\d\d", _section("Retention"), re.M):
        assert f"'{name}'" in migrations, f"docs/operations.md names the schedule {name}, no migration makes it"


def test_the_readmes_link_to_the_guide() -> None:
    assert "docs/operations.md" in (ROOT / "README.md").read_text(encoding="utf-8"), (
        "link docs/operations.md in README.md"
    )
    assert "operations.md" in (ROOT / "deploy" / "README.md").read_text(encoding="utf-8"), (
        "link docs/operations.md in deploy/README.md"
    )
