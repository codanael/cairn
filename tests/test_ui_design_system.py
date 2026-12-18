"""ADR 0061: the UI uses the design system of docs/design-system/ (tokens, base styles, icons, rules).

Static checks, no browser and no build: they keep the rules of docs/ui-design.md ("Cairn rules") true.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
UI_SRC = ROOT / "ui" / "src"
APP = UI_SRC / "app"
KIT = APP / "ui"  # the shared components of the design system
ICONS = KIT / "icons"
SYSTEM = ROOT / "docs" / "design-system"
BUILD = SYSTEM / "handoff" / "build-tokens-css.py"
ICON_ASSETS = SYSTEM / "assets" / "Icons"
LICENCES = ROOT / "ui" / "public" / "third-party-licences.txt"
SHELL_ICONS = ("search", "chevron-down", "chevron-right", "panel-left", "menu", "calendar", "building-2", "x")
STYLE_LIMIT = 4 * 1024  # one component style, like the anyComponentStyle budget of ui/angular.json
GLOBAL_STYLE_LIMIT = 32 * 1024  # ui/src/styles.css while the old rules still live there (docs/ui-design.md)
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
SVG_CHILD = re.compile(r"<(\w+) ([^>]*)></\1>")  # the Lucide SVGs: one flat list of shapes
SVG_ATTR = re.compile(r'([\w-]+)="([^"]*)"')
TS_SHAPE = re.compile(r"\[\s*'(\w+)',\s*\{([^}]*)\}\s*,?\s*\]")  # ['path', { d: '...' }] in an icon file
TS_ATTR = re.compile(r"'?([\w-]+)'?:\s*'([^']*)'")
CSS_VAR_USE = re.compile(r"var\((--[\w-]+)")
CSS_VAR_DEF = re.compile(r"(--[\w-]+)\s*:")
OLD_NAMES = {"--ink", "--muted", "--line", "--link", "--error", "--soft"}  # bridged in styles.css (ADR 0061)


def built_tokens(tmp_path: Path) -> str:
    out = tmp_path / "tokens.css"
    subprocess.run([sys.executable, str(BUILD), str(out)], check=True, capture_output=True)
    return out.read_text()


@pytest.mark.reads_docs
def test_ac1_tokens_css_is_the_output_of_the_build_script(tmp_path: Path) -> None:
    built = built_tokens(tmp_path)
    assert (UI_SRC / "tokens.css").read_text() == built, (
        "regenerate: python3 docs/design-system/handoff/build-tokens-css.py ui/src/tokens.css"
    )
    assert (SYSTEM / "handoff" / "tokens.css").read_text() == built, (
        "regenerate: python3 docs/design-system/handoff/build-tokens-css.py"
    )


@pytest.mark.reads_docs
def test_ac1_dark_theme_only_by_the_attribute(tmp_path: Path) -> None:
    """The app sets data-theme itself (also for "System", from matchMedia): no copy of the dark tokens."""
    built = built_tokens(tmp_path)
    assert '[data-theme="dark"] {' in built
    assert "prefers-color-scheme" not in built


def test_ac2_every_page_gets_the_colours_of_the_tokens() -> None:
    """The old names point to tokens, and every variable a page or styles.css uses is defined (none falls back)."""
    tokens = (UI_SRC / "tokens.css").read_text()
    styles = (UI_SRC / "styles.css").read_text()
    defined = set(CSS_VAR_DEF.findall(tokens)) | set(CSS_VAR_DEF.findall(styles))
    for old in OLD_NAMES:
        assert old in defined, f"{old} is no longer defined: pages still use it"
        bridge = re.search(rf"(?<![\w-]){old}\s*:\s*([^;]+);", styles)
        assert bridge and bridge.group(1).strip().startswith("var(--"), f"{old} must point to a token"
    assert "--error-bg" in defined, "--error-bg is a token that pages still use"
    assert not HEX.search(re.sub(r"/\*.*?\*/", "", styles, flags=re.S)), "styles.css: use a token, not a literal colour"
    sources = [(UI_SRC / "styles.css", styles)] + [
        (path, path.read_text()) for path in sorted(APP.rglob("*.ts")) if not path.name.endswith(".spec.ts")
    ]
    for path, text in sources:
        missing = set(CSS_VAR_USE.findall(text)) - defined
        assert not missing, f"{path} uses undefined variables: {sorted(missing)}"


def test_ac3_styles_css_imports_the_tokens_first() -> None:
    styles = (UI_SRC / "styles.css").read_text()
    without_comments = re.sub(r"/\*.*?\*/", "", styles, flags=re.S).strip()
    assert without_comments.startswith("@import './tokens.css';"), "styles.css must start with the tokens"


def test_ac4_styles_css_stays_small() -> None:
    size = len((UI_SRC / "styles.css").read_bytes())
    assert size < GLOBAL_STYLE_LIMIT, f"ui/src/styles.css is {size} bytes: move rules into components"


def kit_files() -> list[Path]:
    return sorted(p for p in KIT.rglob("*") if p.is_file() and p.suffix in {".ts", ".css", ".html"})


def test_ac5_no_literal_colour_in_the_shared_components() -> None:
    files = kit_files()
    assert files, "ui/src/app/ui/ is empty"
    for path in files:
        if path.name.endswith(".spec.ts"):
            continue
        text = path.read_text()
        assert not HEX.search(text), f"{path}: use a colour token (var(--...)), not a literal colour"
        assert not re.search(r"\brgba?\(|\bhsla?\(", text), f"{path}: use a colour token, not a literal colour"


def component_styles(text: str) -> list[str]:
    """The inline styles of an Angular component: `styles: \\`...\\`` or `styles: [\\`...\\`, ...]`."""
    found: list[str] = []
    for m in re.finditer(r"\bstyles:\s*(\[(?:\s*`[^`]*`\s*,?)*\s*\]|`[^`]*`)", text):
        found += re.findall(r"`([^`]*)`", m.group(1))
    return found


def test_ac6_no_component_style_over_4_kb_in_the_shared_components() -> None:
    for path in kit_files():
        if path.suffix == ".css":
            assert len(path.read_bytes()) <= STYLE_LIMIT, f"{path} is over 4 kB"
        elif path.suffix == ".ts":
            for style in component_styles(path.read_text()):
                assert len(style.encode()) <= STYLE_LIMIT, f"a style of {path} is over 4 kB"


def test_ac6_the_style_size_check_finds_inline_styles() -> None:
    text = "@Component({ selector: 'app-x', styles: [`.a { color: red; }`, `.b {}`] })"
    assert component_styles(text) == [".a { color: red; }", ".b {}"]
    assert component_styles("styles: `.c {}`,") == [".c {}"]
    # A style may hold "]" (an attribute selector): the whole style is still measured.
    text = "styles: [\n    `.d[aria-current] { color: red; }`,\n    `.e {}`,\n  ],"
    assert component_styles(text) == [".d[aria-current] { color: red; }", ".e {}"]


def test_ac7_only_author_and_prefs_write_to_local_storage() -> None:
    """The shell writes no storage by itself: only a choice of the person is kept (docs/ui-design.md)."""
    allowed = {APP / "author.ts", KIT / "prefs.ts"}
    for path in sorted(APP.rglob("*.ts")):
        if path.name.endswith(".spec.ts") or path.relative_to(APP).parts[0] == "api" or path in allowed:
            continue
        assert "localStorage.setItem" not in path.read_text(), f"{path} writes to localStorage"
    assert "localStorage.setItem" in (KIT / "prefs.ts").read_text()


def camel(name: str) -> str:
    head, *rest = name.split("-")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def svg_shapes(name: str) -> list[tuple[str, dict[str, str]]]:
    """The inner elements of one Lucide SVG of the design system, in order."""
    svg = (ICON_ASSETS / f"{name}.svg").read_text()
    children = SVG_CHILD.findall(svg)
    assert children, f"{name}.svg has no shape"
    return [(tag, dict(SVG_ATTR.findall(attributes))) for tag, attributes in children]


def ts_shapes(text: str) -> list[tuple[str, dict[str, str]]]:
    """The elements of an icon file (`['path', { d: '...' }],`), whatever its layout."""
    return [(tag, dict(TS_ATTR.findall(attributes))) for tag, attributes in TS_SHAPE.findall(text)]


@pytest.mark.reads_docs
def test_ac8_one_file_per_icon_copied_from_lucide() -> None:
    files = sorted(ICONS.glob("*.ts"))
    names = {p.stem for p in files}
    assert set(SHELL_ICONS) <= names, f"missing icons: {sorted(set(SHELL_ICONS) - names)}"
    assert "index" not in names, "no barrel file: import each icon from its own file"
    for path in files:
        assert (ICON_ASSETS / f"{path.stem}.svg").exists(), f"{path.stem} is not a Lucide icon of the design system"
        text = path.read_text()
        assert re.search(rf"export const {camel(path.stem)}: IconNode = \[", text), f"{path}: export {camel(path.stem)}"
        assert f'Lucide 0.460.0 "{path.stem}"' in text, f"{path}: say where the icon comes from"
        assert ts_shapes(text) == svg_shapes(path.stem), f"{path} differs from its SVG"


def test_ac8_the_icon_file_check_reads_any_layout() -> None:
    text = (
        "export const x: IconNode = [\n  [\n    'path',\n    { d: 'M18 6 6 18', 'stroke-width': '1' },\n  ],\n"
        "  ['circle', { cx: '1', r: '2' }],\n];"
    )
    assert ts_shapes(text) == [("path", {"d": "M18 6 6 18", "stroke-width": "1"}), ("circle", {"cx": "1", "r": "2"})]


def test_ac8_the_icon_component_holds_no_icon() -> None:
    """One map of all icons would put every icon in the first download."""
    text = (KIT / "icon.ts").read_text()
    assert not re.search(r"from\s*'\./icons/", text), "import each icon where it is used"
    assert not re.search(r"\bd:\s*'", text), "icon.ts draws the icon it is given; it holds no path"


def test_ac9_the_lucide_licence_is_shipped() -> None:
    text = LICENCES.read_text()
    assert "Lucide" in text and "ISC License" in text
    assert "Permission to use, copy, modify, and/or distribute this software" in text
