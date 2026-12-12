"""End-to-end UI tests of the forms in the design system (UI overhaul step 5, ADR 0061).

The item form: labels above the fields, an invalid field that says what is wrong (aria-invalid, aria-describedby),
and Save that stays in view while the form of a class with many attributes is longer than the window. Same harness
as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. It writes nothing.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Locator, Page, expect

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _box(locator: Locator) -> dict[str, float]:
    box = locator.bounding_box()
    assert box is not None
    return dict(box)


def _in_window(page: Page, locator: Locator) -> bool:
    """True when the whole element is inside the window (not below its bottom edge, not above its top)."""
    box = _box(locator)
    height = page.evaluate("() => window.innerHeight")
    return bool(box["y"] >= 0 and box["y"] + box["height"] <= height)


def _open_vm_form(page: Page, url: str) -> None:
    label = str(_scalar(url, "select label from cmdb.ci_class where code = 'virtual_machine'"))
    page.goto("/ui/cis/new")
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_be_visible()
    page.get_by_label("Class").select_option(label=label)
    expect(page.get_by_role("heading", level=2, name="Attributes")).to_be_visible()
    expect(page.get_by_role("status")).to_have_count(0)  # the attributes are loaded


def test_e2e_labels_are_above_their_fields(page: Page, demo_database: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    _open_vm_form(page, demo_database)
    for name in ("Name", "Reason"):
        field = page.get_by_label(name, exact=name == "Name")
        label = page.locator(f"label[for='{field.get_attribute('id')}']")
        above, below = _box(label), _box(field)
        assert above["y"] + above["height"] <= below["y"], name
        assert abs(above["x"] - below["x"]) <= 1, name  # left aligned, one column
    # The form is one column of at most 720 px.
    assert _box(page.locator("form.c-form"))["width"] <= 720


def test_e2e_an_invalid_field_says_what_is_wrong(page: Page, demo_database: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    _open_vm_form(page, demo_database)
    page.get_by_label("Name", exact=True).fill("e2e-form-layout-vm")
    cpu_label = str(_scalar(demo_database, "select label from cmdb.attr_def where code = 'cpu_count' limit 1"))
    cpu = page.get_by_label(cpu_label)
    cpu.fill("many")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("alert")).to_contain_text("Some fields need a fix before saving.")
    expect(cpu).to_have_attribute("aria-invalid", "true")
    # The focus goes to the first field with an error: its label and its error are read, and it is in view.
    expect(cpu).to_be_focused()
    assert _in_window(page, cpu)
    described = cpu.get_attribute("aria-describedby")
    assert described
    error = page.locator(f"[id='{described.split()[0]}']")
    expect(error).to_have_class(re.compile(r"\bfield-error\b"))
    expect(error).to_have_text(f"{cpu_label} must be a whole number.")
    expect(error).to_be_visible()
    # The error is under its field; the fields without an error are not invalid.
    assert _box(error)["y"] > _box(cpu)["y"]
    expect(page.get_by_label("Name", exact=True)).not_to_have_attribute("aria-invalid", "true")
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name = 'e2e-form-layout-vm'") == 0


def test_e2e_save_stays_in_view_on_a_long_form(page: Page, demo_database: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 600})
    _open_vm_form(page, demo_database)
    create = page.get_by_role("button", name="Create")
    # The form of this class is longer than the window: without the sticky bar, Create would be out of view.
    assert page.evaluate("() => document.documentElement.scrollHeight > window.innerHeight + 200")
    assert page.evaluate("() => window.scrollY") == 0
    assert _in_window(page, create)
    page.mouse.wheel(0, 300)
    page.wait_for_function("() => window.scrollY > 0")
    assert _in_window(page, create)
    # A field the focus reaches is not hidden under the bar (WCAG 2.4.11).
    name = page.get_by_label("Name", exact=True)
    reason = page.get_by_label("Reason")
    page.evaluate("() => window.scrollTo(0, 0)")
    reason.focus()
    expect(reason).to_be_focused()
    assert _box(reason)["y"] + _box(reason)["height"] <= _box(page.locator(".c-form__actions"))["y"]
    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    name.focus()
    assert _in_window(page, name)
