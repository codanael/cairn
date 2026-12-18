"""docs/monitoring.md tells the truth about the metrics, and the chart's NetworkPolicy is off unless asked.

The cluster and `helm` are not in the check image, so the chart is checked as text, like the other chart tests.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "monitoring.md").read_text(encoding="utf-8")
CHART = ROOT / "deploy" / "helm" / "cairn"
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


def test_the_network_policy_is_off_by_default() -> None:
    values = (CHART / "values.yaml").read_text(encoding="utf-8")
    assert re.search(r"^networkPolicy:\n(  #.*\n)+  enabled: false\n", values, re.M)
    template = (CHART / "templates" / "networkpolicy.yaml").read_text(encoding="utf-8")
    assert template.startswith("{{- if .Values.networkPolicy.enabled }}")
    assert template.rstrip().endswith("{{- end }}")


def _policies() -> dict[str, str]:
    """The policies of the template by name suffix (`egress`, `egress-api`, ...): the text of each one."""
    template = (CHART / "templates" / "networkpolicy.yaml").read_text(encoding="utf-8")
    found: dict[str, str] = {}
    for part in re.split(r"^---$", template, flags=re.M):
        name = re.search(r"name: \{\{ \.Release\.Name \}\}-([a-z-]+)$", part, re.M)
        if name:
            found[name.group(1)] = part
    return found


def _rules(policy: str) -> list[tuple[str, str]]:
    """Each rule of a policy as (the value that gives its peers, the value that gives its ports)."""
    rules = []
    for block in re.split(r"^    - to:$", policy, flags=re.M)[1:]:
        peers = re.search(r"toYaml (\$egress\.[a-z]+)\.to", block)
        ports = re.search(
            r"port: \{\{ ([^ }|]+)|range ([^ }|]+) \}\}|range splitList .*?(\.Values\.webhooks\.allowedPorts)", block
        )
        port_text = "53" if "port: 53" in block else ""
        if ports:
            port_text = next(g for g in ports.groups() if g)
        assert peers, f"a rule without peers: {block[:80]}"
        rules.append((peers.group(1), port_text))
    return rules


def test_the_network_policy_has_the_policies_and_the_pods_they_select() -> None:
    policies = _policies()
    assert {"api-ingress", "no-ingress", "egress", "egress-api", "egress-worker"} <= set(policies)
    # Pod labels: the API, the worker, the migration Job and the demo Job.
    labels = {
        "cairn-api": "templates/_helpers.tpl",
        "cairn-worker": "templates/worker-deployment.yaml",
        "cairn-migrate": "templates/migrate-job.yaml",
        "cairn-demo-data": "templates/demo-data-job.yaml",
    }
    for name, file in labels.items():
        assert f"app.kubernetes.io/name: {name}" in (CHART / file).read_text(encoding="utf-8"), file
    api = policies["api-ingress"]
    assert 'include "cairn.selector"' in api and "policyTypes: [Ingress]" in api
    assert "$np.ingress.from" in api and "port: 8080" in api and "egress:" not in api
    # The worker and the Jobs accept nothing: an Ingress policy with no rule.
    closed = policies["no-ingress"]
    assert "policyTypes: [Ingress]" in closed and "values: [cairn-worker, cairn-migrate, cairn-demo-data]" in closed
    assert not re.search(r"^  ingress:", closed, re.M) and "egress:" not in closed
    # All four kinds of pod open DNS, the database and the collector, and nothing else.
    every = policies["egress"]
    assert "policyTypes: [Egress]" in every
    assert "values: [cairn-api, cairn-worker, cairn-migrate, cairn-demo-data]" in every
    assert _rules(every) == [
        ("$egress.dns", "53"),
        ("$egress.database", "$egress.database.port"),
        ("$egress.otlp", "$egress.otlp.port"),
    ]
    assert "{{- if .Values.otlpEndpoint }}" in every.split("$egress.otlp.to")[0].rsplit("- to:", 1)[0]
    # Only the API reads the keys of the issuer.
    oidc = policies["egress-api"]
    assert 'include "cairn.selector"' in oidc and "policyTypes: [Egress]" in oidc
    assert _rules(oidc) == [("$egress.oidc", "$egress.oidc.port")]
    # Only the worker sends mail and webhooks and reads the sources, each rule on its own feature.
    worker = policies["egress-worker"]
    assert "app.kubernetes.io/name: cairn-worker" in worker and "policyTypes: [Egress]" in worker
    assert _rules(worker) == [
        ("$egress.smtp", ".Values.email.port"),
        ("$egress.webhooks", ".Values.webhooks.allowedPorts"),
        ("$egress.sources", "$egress.sources.ports"),
    ]
    template = (CHART / "templates" / "networkpolicy.yaml").read_text(encoding="utf-8")
    assert "$smtp := and .Values.email.host $egress.smtp.to" in template
    assert "$webhooks := and .Values.webhooks.allowedHosts $egress.webhooks.to" in template
    assert "or $smtp $webhooks $egress.sources.to" in template, "the worker policy must not render with no rule"


def test_the_network_policy_stops_an_incomplete_setting() -> None:
    template = (CHART / "templates" / "networkpolicy.yaml").read_text(encoding="utf-8")
    values = (CHART / "values.yaml").read_text(encoding="utf-8").split("networkPolicy:")[1]
    required = re.findall(r"\{\{ fail \"(networkPolicy\.[a-zA-Z.]+) is required", template)
    # Contains, not equals: each rule that needs a peer has its message, and each value is in values.yaml.
    for key in (
        "ingress.from",
        "egress.dns.to",
        "egress.database.to",
        "egress.oidc.to",
        "egress.otlp.to",
        "egress.smtp.to",
    ):
        assert f"networkPolicy.{key}" in required, key
    for key in required:
        assert f"{key.split('.')[-1]}:" in values, key
