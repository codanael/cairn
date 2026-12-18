"""docs/monitoring.md tells the truth about the metrics and the log messages of the code."""

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.reads_docs
ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "monitoring.md").read_text(encoding="utf-8")
CREATORS = {
    "create_counter": "counter",
    "create_histogram": "histogram",
    "create_up_down_counter": "up-down counter",
    "create_gauge": "gauge",
    "create_observable_counter": "observable counter",
    "create_observable_gauge": "observable gauge",
    "create_observable_up_down_counter": "observable up-down counter",
}


def _metrics_of_the_code() -> dict[str, tuple[str, str]]:
    """Name -> (type, unit) of every metric the code creates."""
    found: dict[str, tuple[str, str]] = {}
    for path in (ROOT / "src" / "cairn").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in CREATORS:
                first = node.args[0] if node.args else None
                assert isinstance(first, ast.Constant) and isinstance(first.value, str), (
                    f"{path}:{node.lineno} creates a metric with a name that is not a string literal: "
                    "write the name as a literal, so that docs/monitoring.md can list it"
                )
                unit = next((k.value for k in node.keywords if k.arg == "unit"), None)
                assert isinstance(unit, ast.Constant) and isinstance(unit.value, str), (
                    f"{path}:{node.lineno} creates {first.value} without a literal unit="
                )
                found[first.value] = (CREATORS[node.func.attr], unit.value)
    return found


def _section(title: str) -> str:
    return DOC.split(f"\n## {title}\n")[1].split("\n## ")[0]


def test_every_metric_of_the_code_is_in_the_table_of_the_doc() -> None:
    table = _section("Metrics")
    code = _metrics_of_the_code()
    missing = sorted(n for n in code if f"| `{n}` |" not in table)
    assert not missing, f"add these metrics to the table of docs/monitoring.md (name, type, unit, labels): {missing}"
    for name, (kind, unit) in code.items():
        cells = [c.strip() for c in next(r for r in table.splitlines() if r.startswith(f"| `{name}` |")).split("|")]
        assert cells[2] == kind and cells[3] == unit, (
            f"docs/monitoring.md says {name} is {cells[2]} in {cells[3]}: the code makes a {kind} in {unit}"
        )


def test_the_table_of_the_doc_lists_only_metrics_of_the_code() -> None:
    listed = set(re.findall(r"^\| `([a-z_.]+)` \|", _section("Metrics"), re.M))
    extra = sorted(listed - set(_metrics_of_the_code()))
    assert not extra, f"docs/monitoring.md lists metrics that no code creates: remove or fix {extra}"


def test_every_alert_names_a_metric_the_code_creates() -> None:
    alerts = _section("Suggested alerts")
    named = re.findall(r"^- Metric: `([^`]+)`", alerts, re.M)
    assert len(named) >= 5
    unknown = sorted(set(named) - set(_metrics_of_the_code()))
    assert not unknown, f"an alert of docs/monitoring.md names a metric that no code creates: fix {unknown}"
    for title in re.findall(r"^### (.+)$", alerts, re.M):
        body = alerts.split(f"### {title}\n")[1].split("\n### ")[0]
        assert "- Condition:" in body and "- What to do:" in body, f"alert '{title}' needs a Condition and a What to do"
        assert "- Metric:" in body or "- Log:" in body, f"alert '{title}' needs a Metric or a Log line"


def test_every_log_alert_quotes_a_message_of_the_code() -> None:
    alerts = _section("Suggested alerts")
    quoted = re.findall(r"^- Log: (.+)$", alerts, re.M)
    messages = set(re.findall(r"`([^`]+)`", " ".join(quoted)))
    code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "cairn").rglob("*.py"))
    missing = [m for m in messages if re.fullmatch(r"[a-z ]+", m) and f'"{m}"' not in code]
    assert not missing, f"a log alert of docs/monitoring.md quotes a message that no code writes: fix {missing}"
    assert {"feed import failed", "stale jobs taken back"} <= messages


def test_the_deploy_readme_links_the_monitoring_doc() -> None:
    assert "docs/monitoring.md" in (ROOT / "deploy" / "README.md").read_text(encoding="utf-8")
