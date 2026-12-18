"""docs/monitoring.md tells the truth about the metrics, and the chart's NetworkPolicy is off unless asked.

The cluster and `helm` are not in the check image, so the chart is checked as text, like the other chart tests.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "monitoring.md").read_text(encoding="utf-8")
CHART = ROOT / "deploy" / "helm" / "cairn"
CREATORS = {"create_counter", "create_histogram", "create_up_down_counter", "create_gauge", "create_observable_gauge"}


def _metrics_of_the_code() -> set[str]:
    names: set[str] = set()
    for path in (ROOT / "src" / "cairn").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in CREATORS:
                first = node.args[0] if node.args else None
                assert isinstance(first, ast.Constant) and isinstance(first.value, str), (
                    f"{path}:{node.lineno} creates a metric with a name that is not a string literal: "
                    "write the name as a literal, so that docs/monitoring.md can list it"
                )
                names.add(first.value)
    return names


def _section(title: str) -> str:
    return DOC.split(f"\n## {title}\n")[1].split("\n## ")[0]


def test_every_metric_of_the_code_is_in_the_table_of_the_doc() -> None:
    table = _section("Metrics")
    missing = sorted(n for n in _metrics_of_the_code() if f"| `{n}` |" not in table)
    assert not missing, f"add these metrics to the table of docs/monitoring.md (name, type, unit, labels): {missing}"


def test_the_table_of_the_doc_lists_only_metrics_of_the_code() -> None:
    listed = set(re.findall(r"^\| `([a-z_.]+)` \|", _section("Metrics"), re.M))
    extra = sorted(listed - _metrics_of_the_code())
    assert not extra, f"docs/monitoring.md lists metrics that no code creates: remove or fix {extra}"


def test_every_alert_names_a_metric_the_code_creates() -> None:
    alerts = _section("Suggested alerts")
    named = re.findall(r"^- Metric: `([^`]+)`", alerts, re.M)
    assert len(named) >= 5
    unknown = sorted(set(named) - _metrics_of_the_code())
    assert not unknown, f"an alert of docs/monitoring.md names a metric that no code creates: fix {unknown}"
    for title in re.findall(r"^### (.+)$", alerts, re.M):
        body = alerts.split(f"### {title}\n")[1].split("\n### ")[0]
        assert "- Condition:" in body and "- What to do:" in body, f"alert '{title}' needs a Condition and a What to do"


def test_the_deploy_readme_links_the_monitoring_doc() -> None:
    assert "docs/monitoring.md" in (ROOT / "deploy" / "README.md").read_text(encoding="utf-8")


def test_the_network_policy_is_off_by_default() -> None:
    values = (CHART / "values.yaml").read_text(encoding="utf-8")
    assert re.search(r"^networkPolicy:\n(  #.*\n)+  enabled: false\n", values, re.M)
    template = (CHART / "templates" / "networkpolicy.yaml").read_text(encoding="utf-8")
    assert template.startswith("{{- if .Values.networkPolicy.enabled }}")
    assert template.rstrip().endswith("{{- end }}")


def test_the_network_policy_selects_the_pods_and_stops_an_incomplete_setting() -> None:
    template = (CHART / "templates" / "networkpolicy.yaml").read_text(encoding="utf-8")
    # Pod labels: the API, the worker, the migration Job and the demo Job.
    labels = {
        "cairn-api": "templates/_helpers.tpl",
        "cairn-worker": "templates/worker-deployment.yaml",
        "cairn-migrate": "templates/migrate-job.yaml",
        "cairn-demo-data": "templates/demo-data-job.yaml",
    }
    for name, file in labels.items():
        assert f"app.kubernetes.io/name: {name}" in (CHART / file).read_text(encoding="utf-8"), file
        assert name in template, f"the NetworkPolicy must select the pods {name}"
    assert "policyTypes: [Ingress]" in template and "port: 8080" in template
    # Only the worker gets the outgoing rules of mail, webhooks and sources.
    worker = template.split("-egress-worker")[1]
    for key in ("$egress.smtp.to", "$egress.webhooks.to", "$egress.sources.to"):
        assert key in worker
    # Each value of the setting has an entry in values.yaml, and a missing required one fails at render time.
    values = (CHART / "values.yaml").read_text(encoding="utf-8")
    for key in re.findall(r"\{\{ fail \"(networkPolicy\.[a-zA-Z.]+) is required", template):
        leaf = key.split(".")[-1]
        assert f"{leaf}:" in values.split("networkPolicy:")[1], key
    assert template.count("{{ fail ") == 8
