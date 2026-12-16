"""UX plan step U18: the organization scope of the top bar. Static checks of the UI, no browser and no build.

- The panel of the scope and the MultiSelect part load on first use: the first download stays under its budget.
- The router's serializer carries the scope (`?org=`) on every internal address: a page never adds it by hand.
- Every call of an API operation that takes `scope` (the lists with the organization filter) passes it on.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "ui" / "src" / "app"
KIT = APP / "ui"


def _sources() -> list[Path]:
    """The code of the UI, without the generated API client and the unit tests."""
    return sorted(
        p
        for p in APP.rglob("*.ts")
        if not p.name.endswith(".spec.ts") and "api" not in p.relative_to(APP).parts[:1] and p.name != "testing.ts"
    )


# Calls that search every organization the person reads on purpose, whatever the scope.
NOT_SCOPED = {
    "find-api.ts": "Find an item (top bar): a CVE id is found wherever its items are, as the address bar search",
    "record-links-api.ts": "the picker of the item a record links to: any item the person reads",
}


def _camel(operation_id: str) -> str:
    head, *rest = operation_id.split("_")
    return head + "".join(word.capitalize() for word in rest)


def test_the_scope_panel_and_the_multi_select_load_on_first_use() -> None:
    top_bar = (KIT / "top-bar.ts").read_text()
    assert re.search(r"@defer \([^)]*\)\s*\{\s*<app-scope-panel", top_bar), "load <app-scope-panel> in a @defer block"
    for path in _sources():
        if path == KIT / "top-bar.ts":
            continue
        text = path.read_text()
        assert not re.search(r"from '\./(?:ui/)?scope-panel'", text), (
            f"{path.relative_to(ROOT)} imports the panel of the scope: only the top bar does, in a @defer block"
        )
    assert "multi-select" not in top_bar, "the top bar must not import the MultiSelect: its panel does, loaded later"


def test_the_router_serializer_carries_the_scope() -> None:
    config = (APP / "app.config.ts").read_text()
    assert re.search(r"provide:\s*UrlSerializer,\s*useClass:\s*ScopedUrlSerializer", config)
    assert "OrgScope).follow(" in config
    for path in _sources():
        if path.name in {"org-scope.ts", "scope-panel.ts"}:
            continue
        text = path.read_text()
        assert not re.search(r"""[?&]org=|['"]org['"]\s*:|\borg:\s*[^,}]*\.ids\(""", text), (
            f"{path.relative_to(ROOT)} writes the scope `org` into an address by hand: the router's serializer"
            " (ScopedUrlSerializer of org-scope.ts) adds it to every internal address"
        )


def test_every_call_of_an_operation_with_a_scope_passes_it() -> None:
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    scoped = {
        _camel(op["operationId"])
        for methods in doc["paths"].values()
        for op in methods.values()
        if any(p.get("name") == "scope" and p.get("in") == "query" for p in op.get("parameters", []))
    }
    assert {"listCis", "listVulnerabilities", "vulnerabilityExposed", "qualitySummary"} <= scoped
    found = []
    for path in _sources():
        if path.relative_to(APP).as_posix() in NOT_SCOPED:
            continue
        text = path.read_text()
        for name in sorted(scoped):
            calls = re.search(rf"from '\./(?:\.\./)?api/sdk/{name}\.gen'", text)
            if calls and not re.search(r"\bscope\b|\borgQuery\(", text):
                found.append(f"{path.relative_to(ROOT)}: {name}")
    assert not found, (
        "pass the organization scope of the top bar (`scope`, from OrgScope.query() or OrganizationFilter.scope)"
        " to these calls:\n" + "\n".join(found)
    )
