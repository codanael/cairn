"""A dynamic `import('./…')` of the UI ends its chain with `.catch(…)` (review of UX plan step U12).

The item page loaded a chunk with `import('./value-origin').then(m => m.sourceFields(...).then(...), () => undefined)`:
when the page was gone before the chunk arrived, the inner call threw, nothing caught it, and the unit tests ended
with "unhandled rejection" (exit code 1) though every test passed. A chain that ends with `.catch` cannot leave such
an error. The routes (`app.routes.ts`) are not checked: the router handles a chunk that fails. An `import()` that is
awaited or returned is handled by its caller.
"""

import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "ui" / "src" / "app"
DYNAMIC = re.compile(r"\bimport\(\s*'\./")


def _chain(source: str, start: int) -> str:
    """The text of the statement that starts at `start`, up to its `;` outside any bracket (or the end)."""
    depth = 0
    for i in range(start, len(source)):
        ch = source[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                return source[start:i]
        elif ch == ";" and depth == 0:
            return source[start:i]
    return source[start:]


def _uncaught_imports(source: str) -> list[str]:
    """The dynamic imports of a file whose chain is not awaited, not returned and does not end with `.catch(`."""
    found = []
    for m in DYNAMIC.finditer(source):
        before = source[: m.start()].rstrip()
        if before.endswith(("await", "return")):
            continue
        chain = _chain(source, m.start())
        if not re.search(r"\.catch\([^()]*(\([^()]*\)[^()]*)*\)\s*$", chain.strip()):
            found.append(chain.splitlines()[0])
    return found


def test_the_check_finds_a_chain_without_catch() -> None:
    bad = "import('./value-origin').then(\n  (m) => m.load().then((x) => use(x)),\n  () => undefined,\n);"
    assert _uncaught_imports(bad)
    good = "import('./value-origin')\n  .then((m) => m.load())\n  .then((x) => use(x))\n  .catch(() => undefined);"
    assert not _uncaught_imports(good)
    assert not _uncaught_imports("const m = await import('./value-origin');")
    assert not _uncaught_imports("load() {\n  return import('./x').then((m) => m.X);\n}")
    # A catch inside the chain, not at its end, leaves the last step uncaught.
    assert _uncaught_imports("import('./x').catch(() => null).then((m) => m.run());")


def test_dynamic_imports_of_the_ui_end_with_a_catch() -> None:
    sources = [p for p in APP.rglob("*.ts") if not p.name.endswith(".spec.ts") and p.name != "app.routes.ts"]
    assert sources, "no UI sources found"
    uncaught = {str(p.relative_to(APP)): found for p in sources if (found := _uncaught_imports(p.read_text()))}
    assert not uncaught, (
        f"end the chain of these dynamic imports with .catch(...): {uncaught}. A step that throws later (a page"
        " destroyed before the chunk arrives) is otherwise an unhandled rejection"
    )
