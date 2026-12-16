"""The styles of a component reach its own host element with `:host`, never with its host class (UX plan step U16).

Angular gives a component's styles the attribute of its template (`[_ngcontent-…]`); its host element has another one
(`[_nghost-…]`). So `.c-sources .c-table td` in the styles of a component with `host: { class: 'c-sources' }` matches
nothing, and the rule is silently lost (the list of sources was too wide for this reason, and three other pages had
such dead rules). Components with `ViewEncapsulation.None` (the design system in `ui/`) are not concerned.
"""

import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "ui" / "src" / "app"
COMPONENT = re.compile(r"@Component\(\{(.*?)\n\}\)", re.S)
HOST_CLASS = re.compile(r"host:\s*\{[^}]*?\bclass:\s*'([^']*)'")
STYLES = re.compile(r"styles:\s*`(.*?)`", re.S)


def _dead_selectors(source: str) -> list[str]:
    """The host classes that the styles of a component of this file name as a selector."""
    found = []
    for block in COMPONENT.findall(source):
        if "ViewEncapsulation.None" in block:
            continue
        host, styles = HOST_CLASS.search(block), STYLES.search(block)
        if host is None or styles is None:
            continue
        for name in host.group(1).split():
            if re.search(r"(^|[\s,}>~+(])\." + re.escape(name) + r"(?![\w-])", styles.group(1)):
                found.append(name)
    return found


def test_the_check_finds_a_host_class_in_the_styles() -> None:
    bad = (
        "@Component({\n  host: { class: 'c-page--list c-x' },\n"
        "  styles: `\n    .c-x .c-table td { color: red; }\n  `,\n})"
    )
    assert _dead_selectors(bad) == ["c-x"]
    good = bad.replace(".c-x .c-table", ":host .c-table")
    assert _dead_selectors(good) == []
    # A class that starts with the host class (an element of the template) is fine.
    assert _dead_selectors(bad.replace(".c-x .c-table", ".c-x__row")) == []
    none = bad.replace("host:", "encapsulation: ViewEncapsulation.None,\n  host:")
    assert _dead_selectors(none) == []


def test_component_styles_reach_their_host_with_host() -> None:
    sources = [p for p in APP.rglob("*.ts") if not p.name.endswith(".spec.ts")]
    assert sources, "no UI sources found"
    dead = {str(p.relative_to(APP)): found for p in sources if (found := _dead_selectors(p.read_text()))}
    assert not dead, (
        f"these styles name the host class of their own component, which matches nothing: {dead}. Write `:host`"
        " (or `:host .child`) instead of `.<host class>`, or put the class on an element of the template"
    )
