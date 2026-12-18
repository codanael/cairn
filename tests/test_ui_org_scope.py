"""UX plan step U18: the organization scope of the top bar. Static checks of the UI, no browser and no build.

- The panel of the scope and the MultiSelect part load on first use: the first download stays under its budget.
- The router's serializer carries the scope (`?org=`) on every internal address: a page never adds it by hand.
- Every call of an API operation that takes `scope` (the lists with the organization filter) passes it on: each
  method of the API wrappers (QualityApi, VulnerabilitiesApi, PatchesApi, ApiService) that calls such an operation is
  listed, and each call of these methods passes the scope, unless NOT_SCOPED_CALLS says why not (review of U18).
- Each page that follows the scope (SCOPED_PAGES of org-scope.ts) reads `queryParamMap`: a new scope changes only the
  query of the address, and the page must read its list again (review of U18: the page of an advisory kept the old one).
"""

import json
import re
from collections.abc import Iterator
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


# The methods of the API wrappers that call an operation with `scope`, by class and file. Each takes the scope (in its
# own argument `scope`, or in an OrganizationFilter, which RankedQuery and PatchQuery extend, or in CiQuery and
# QualityExportOptions).
SCOPED_WRAPPERS: dict[str, tuple[str, frozenset[str]]] = {
    "QualityApi": ("quality-api.ts", frozenset({"rules", "summary", "rule", "items", "exportFile"})),
    "VulnerabilitiesApi": ("vulnerabilities-api.ts", frozenset({"ranked", "detail", "exposed", "trend"})),
    "PatchesApi": ("patches-api.ts", frozenset({"patches", "patchItems"})),
    "ApiService": ("api.service.ts", frozenset({"listCis"})),
}

# A parameter list that takes the scope.
TAKES_SCOPE = re.compile(r"\bscope\b|OrganizationFilter|RankedQuery|PatchQuery|CiQuery|QualityExportOptions")

# Methods of the wrappers that call an operation with `scope` but do not take it, and why.
WRAPPERS_WITHOUT_SCOPE = {
    "VulnerabilitiesApi.decisions": "the decisions of one CVE or one item, a record of what was decided: not narrowed",
}

# Calls of a scoped wrapper method that do not pass the scope on purpose ("file: method"), and why.
NOT_SCOPED_CALLS = {
    "home.ts: summary": "Home is out of the scope for now (docs/design-system/layout.md, Organization scope)",
    "home-security.ts: ranked": "Home is out of the scope for now (docs/design-system/layout.md, Organization scope)",
    "home-security.ts: detail": "Home is out of the scope for now (docs/design-system/layout.md, Organization scope)",
    "home-security.ts: trend": "Home is out of the scope for now (docs/design-system/layout.md, Organization scope)",
    "dashboard-editor.ts: rules": "the categories of the rules, for a tile of a dashboard: no counts are shown",
    "quality-editor.ts: rules": "the editor of a rule reads the other rules (their codes), not their counts",
    "quality-editor.ts: rule": "the editor of a rule reads the rule it changes, not its counts",
    "rel-add.ts: listCis": "the picker of the item a relationship links to: any item the person reads",
    "ui/combobox.ts: listCis": "the suggestions of Find an item (top bar): any item the person reads",
}

# Words of an argument list that carry the scope: the scope itself, or an OrganizationFilter that holds it.
SCOPE_WORDS = re.compile(r"\bscope\b|orgScope|[fF]ilter\b|[fF]ilter\(")


def _arguments(text: str, start: int) -> str:
    """The text between the parenthesis at `start` and the one that closes it."""
    depth = 0
    for n in range(start, len(text)):
        if text[n] == "(":
            depth += 1
        elif text[n] == ")":
            depth -= 1
            if depth == 0:
                return text[start + 1 : n]
    return text[start + 1 :]


def unscoped_calls(text: str, wrappers: dict[str, frozenset[str]]) -> Iterator[str]:
    """The scoped methods called here without the scope: `this.<field>.<method>(` or `inject(<Class>).<method>(`."""
    receivers: dict[str, frozenset[str]] = {}
    for field, cls in re.findall(r"(\w+)\s*=\s*inject\((\w+)\)", text):
        if cls in wrappers:
            receivers[rf"this\.{field}"] = wrappers[cls]
    for cls, methods in wrappers.items():
        receivers[rf"inject\({cls}\)"] = methods
    for receiver, methods in receivers.items():
        for call in re.finditer(rf"{receiver}\s*\.(\w+)\(", text):
            if call.group(1) in methods and not SCOPE_WORDS.search(_arguments(text, call.end() - 1)):
                yield call.group(1)


def _methods(text: str) -> dict[str, str]:
    """The methods of the classes of a file and their code (a method starts a line with two spaces of indent)."""
    heads = list(re.finditer(r"^  (?:async )?(\w+)\((.*)$", text, re.MULTILINE))
    return {
        head.group(1): text[head.start() : heads[n + 1].start() if n + 1 < len(heads) else len(text)]
        for n, head in enumerate(heads)
    }


def _scoped_operations() -> set[str]:
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    return {
        _camel(op["operationId"])
        for methods in doc["paths"].values()
        for op in methods.values()
        if any(p.get("name") == "scope" and p.get("in") == "query" for p in op.get("parameters", []))
    }


def test_the_list_of_scoped_wrapper_methods_is_complete() -> None:
    scoped = _scoped_operations()
    for cls, (file, listed) in SCOPED_WRAPPERS.items():
        methods = _methods((APP / file).read_text())
        calling = {name for name, code in methods.items() if any(re.search(rf"\b{op}\(", code) for op in scoped)} - {
            name.split(".")[1] for name in WRAPPERS_WITHOUT_SCOPE if name.startswith(f"{cls}.")
        }
        assert calling == listed, (
            f"{file}: the methods of {cls} that call an operation with `scope` are {sorted(calling)}; list them in"
            " SCOPED_WRAPPERS of tests/test_ui_org_scope.py (and give them the scope), or in WRAPPERS_WITHOUT_SCOPE"
            " with the reason"
        )
        for name in listed:
            head = methods[name].split("{", 1)[0]
            assert re.search(TAKES_SCOPE, head), (
                f"{file}: {cls}.{name} calls an operation with `scope` but does not take it: add a parameter `scope`"
            )


def test_every_call_of_a_scoped_wrapper_method_passes_the_scope() -> None:
    wrappers = {cls: methods for cls, (_, methods) in SCOPED_WRAPPERS.items()}
    own = {file for file, _ in SCOPED_WRAPPERS.values()}
    found = []
    allowed = set()
    for path in _sources():
        name = path.relative_to(APP).as_posix()
        if name in own:
            continue
        for method in unscoped_calls(path.read_text(), wrappers):
            if f"{name}: {method}" in NOT_SCOPED_CALLS:
                allowed.add(f"{name}: {method}")
            else:
                found.append(f"{path.relative_to(ROOT)}: {method}")
    assert not found, (
        "pass the organization scope of the top bar to these calls (`scope: this.orgScope.query()`, or an"
        " OrganizationFilter with `scope`), or say why not in NOT_SCOPED_CALLS of tests/test_ui_org_scope.py:\n"
        + "\n".join(sorted(set(found)))
    )
    stale = sorted(set(NOT_SCOPED_CALLS) - allowed)
    assert not stale, f"NOT_SCOPED_CALLS names calls that pass the scope now, or are gone: remove {stale}"


def test_the_call_check_finds_a_call_without_the_scope() -> None:
    wrappers = {"QualityApi": frozenset({"rules", "summary"}), "ApiService": frozenset({"listCis"})}
    code = """
      private readonly quality = inject(QualityApi);
      private readonly api = inject(ApiService);
      load() {
        this.quality.rules(organization, scope);
        this.quality.summary(null, 30);
        this.api.listCis({ q, limit: 5, scope: this.orgScope.query() });
        this.api.listCis({ q: words, limit: (n + 1) });
        void inject(QualityApi)
          .rules(null)
          .then(() => undefined);
        this.quality.items(code);
      }
    """
    assert sorted(unscoped_calls(code, wrappers)) == ["listCis", "rules", "summary"]


def _routes_of_scoped_pages() -> list[tuple[str, str]]:
    """The paths and components of the routes of app.routes.ts that follow the scope (SCOPED_PAGES of org-scope.ts)."""
    pages = re.search(r"SCOPED_PAGES: readonly string\[\] = \[([^\]]*)\]", (APP / "org-scope.ts").read_text())
    assert pages, "SCOPED_PAGES of org-scope.ts not found"
    prefixes = re.findall(r"'([^']*)'", pages.group(1))
    out = []
    for path, rest in re.findall(r"\{ path: '([^']*)',(.*)\}", (APP / "app.routes.ts").read_text()):
        url = f"/{path}"
        if not any(url == p or (p != "/" and url.startswith(f"{p}/")) for p in prefixes):
            continue
        component = re.search(r"component: (\w+)|m\.(\w+)\)|loadComponent: (\w+)\b", rest)
        assert component, f"app.routes.ts: no component found for the path '{path}'"
        out.append((url, next(g for g in component.groups() if g)))
    return out


# Routes that follow the scope but list nothing: they need not read the query again.
NOT_LISTS = {
    "qualityEditor": "the editor of a rule (new and edit): a form, with no count and no list",
}


def test_every_page_that_follows_the_scope_reads_the_query_again() -> None:
    routes = _routes_of_scoped_pages()
    assert {c for _, c in routes} >= {"CiList", "Vulnerabilities", "CveDetail", "Patches", "PatchDetail"}
    classes: dict[str, str] = {}
    for path in _sources():
        text = path.read_text()
        heads = list(re.finditer(r"^export class (\w+)", text, re.MULTILINE))
        for n, head in enumerate(heads):
            classes[head.group(1)] = text[head.start() : heads[n + 1].start() if n + 1 < len(heads) else len(text)]
    missing = []
    for url, component in routes:
        if component in NOT_LISTS:
            continue
        assert component in classes, f"the component {component} of the route {url} is not found"
        # Not `snapshot.queryParamMap`: read once, it misses a new scope (the page of an advisory did, review of U18).
        if not re.search(r"(?<!snapshot\.)queryParamMap\b", classes[component]):
            missing.append(f"{url}: {component}")
    assert not missing, (
        "these pages follow the scope but do not follow `queryParamMap`: a new scope (or Back to another organization)"
        " changes only the query, so subscribe to `route.queryParamMap` and read the list again when the filter"
        " changes (as CveDetail does):\n" + "\n".join(missing)
    )
