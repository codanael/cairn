"""ADR 0061, UI overhaul step 9: the last checks of the design system, once every page has moved.

Static checks, no browser and no build. tests/test_ui_design_system.py keeps the rules of step 1; these are the
stricter ones of the end of the overhaul (docs/ui-design.md, "Cairn rules").
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_SRC = ROOT / "ui" / "src"
APP = UI_SRC / "app"
KIT = APP / "ui"
STYLES = UI_SRC / "styles.css"
GLOBAL_STYLE_LIMIT = 24 * 1024  # ui/src/styles.css once the old rules are gone (docs/ui-design.md)
OLD_NAMES = ("--ink", "--muted", "--line", "--link", "--error", "--soft")
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")


def sources() -> list[Path]:
    """The code and styles of the UI, without the generated API client and the unit tests."""
    return sorted(
        p
        for p in UI_SRC.rglob("*")
        if p.is_file()
        and p.suffix in {".ts", ".css", ".html"}
        and not p.name.endswith(".spec.ts")
        and "api" not in p.relative_to(UI_SRC).parts[1:2]
        and p.name != "tokens.css"
    )


def test_ac1_styles_css_is_under_24_kb() -> None:
    size = len(STYLES.read_bytes())
    assert size < GLOBAL_STYLE_LIMIT, f"ui/src/styles.css is {size} bytes: move rules into components"


def test_ac2_no_page_or_style_uses_the_old_variable_names() -> None:
    files = sources()
    assert STYLES in files and KIT / "top-bar.ts" in files
    for path in files:
        text = path.read_text()
        for old in OLD_NAMES:
            assert not re.search(rf"var\(\s*{old}\s*[,)]", text), f"{path} uses {old}: use its token"


def test_ac2_the_old_names_are_only_defined_in_the_bridge() -> None:
    """They stay defined only because tests/test_ui_design_system.py (ac2) asks for them."""
    for path in sources():
        if path == STYLES:
            continue
        text = path.read_text()
        for old in OLD_NAMES:
            assert not re.search(rf"(?<![\w-]){old}\s*:", text), f"{path} defines {old}"


def test_ac3_no_literal_colour_on_any_page() -> None:
    for path in sources():
        if path.suffix != ".ts":
            continue
        text = path.read_text()
        assert not HEX.search(text), f"{path}: use a colour token (var(--...)), not a literal colour"
        assert not re.search(r"\brgba?\(|\bhsla?\(", text), f"{path}: use a colour token, not a literal colour"


def test_ac4_every_page_passed_in_dark_so_the_app_sets_the_theme() -> None:
    """index.html no longer forces light: the app sets data-theme from the Display menu (light by default)."""
    index = (UI_SRC / "index.html").read_text()
    assert "data-theme" not in index
    app = (APP / "app.ts").read_text()
    assert "setAttribute('data-theme'" in app
    assert "THEME_CHOICE = true" in (KIT / "prefs.ts").read_text()


def test_ac5_the_suggestions_and_the_menus_of_the_top_bar_load_on_first_use() -> None:
    """They stay out of the first download: only the top bar refers to them, inside @defer blocks."""
    top_bar = (KIT / "top-bar.ts").read_text()
    assert re.search(r"@defer \(on interaction\(find\)[^)]*\)\s*\{\s*<app-combobox", top_bar)
    assert re.search(r"@defer \([^)]*\)\s*\{\s*<app-display-panel", top_bar)
    assert re.search(r"@defer \([^)]*\)\s*\{\s*<app-past-date-panel", top_bar)
    for path in sources():
        if path == KIT / "top-bar.ts":
            continue
        text = path.read_text()
        assert not re.search(r"from '\./(?:ui/)?(?:combobox|top-bar-panels)'", text), f"{path} imports a deferred part"
