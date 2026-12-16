"""UX plan step U12: on the item page, a form that adds something stays closed until asked (`ui/open-form.ts`).

A form that is always open makes a long page for every writer, and the next part copies it. This check reads the
parts the item page uses (the files `ci-detail.ts` imports, and the files they import) and asks that each one with
an "Add …" form puts it in `app-open-form`.
"""

import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "ui" / "src" / "app"
IMPORT = re.compile(r"""^import\s[^;]*?from\s+'\./([\w-]+)';""", re.M | re.S)
# The title of a form that adds: `<h3 id="contact-add-title">Add a contact</h3>`, or the title given by an input.
ADD_TITLE = re.compile(r"<h[23][^>]*>\s*(Add\s|\{\{\s*heading\(\)\s*\}\})")


def _item_page_parts() -> set[str]:
    """The local files the item page imports, directly or through another local file (not the `ui/` parts)."""
    seen: set[str] = set()
    todo = ["ci-detail"]
    while todo:
        name = todo.pop()
        if name in seen or not (APP / f"{name}.ts").exists():
            continue
        seen.add(name)
        todo.extend(IMPORT.findall((APP / f"{name}.ts").read_text()))
    return seen


def _open_add_forms(source: str) -> bool:
    """True when the file has a form that adds and no `app-open-form`."""
    return bool(ADD_TITLE.search(source)) and "<app-open-form" not in source


def test_the_check_finds_an_open_add_form() -> None:
    assert _open_add_forms('<form><h3 id="x">Add a contact</h3></form>')
    assert _open_add_forms("<form><h3 [id]=\"ids('title')\">{{ heading() }}</h3></form>")
    assert not _open_add_forms('<app-open-form label="Add a contact"><ng-template><h3>Add a contact</h3>')
    assert not _open_add_forms("<h3>Contacts</h3>")


def test_the_parts_of_the_item_page_are_found() -> None:
    parts = _item_page_parts()
    assert {"ci-detail", "ci-contacts", "rel-add", "ci-apis"} <= parts


def test_add_forms_of_the_item_page_stay_closed_until_asked() -> None:
    open_forms = sorted(p for p in _item_page_parts() if _open_add_forms((APP / f"{p}.ts").read_text()))
    assert not open_forms, (
        f"put the 'Add …' form of {open_forms} in <app-open-form> (ui/open-form.ts): on the item page a form that"
        " adds stays closed behind its button until asked, and Save or Cancel calls close() (UX plan U12)"
    )
