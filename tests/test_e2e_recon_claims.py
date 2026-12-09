"""End-to-end UI tests of "which source wins" and the manual lock (roadmap 4.2, part 1, ADR 0030).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. The tests run in order: an administrator writes the rules on the page "Which source wins"
(vCenter before edits by hand for the CPU count of virtual machines); a person who edits that field of an item the
source claims is refused; after an unlock the item shows the source's value. The apply step of a run (step 4) does not
exist yet: the claim of the source is written in SQL.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import re
import urllib.error
import urllib.request

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

VM = "e2e-claims-vm"


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _call(base: str, method: str, path: str, body: object = None) -> tuple[int, object]:
    """A call of the API, as a script would make it (sign-in off: no token)."""
    request = urllib.request.Request(  # noqa: S310 (the test server on 127.0.0.1)
        base + path,
        data=None if body is None else json.dumps(body).encode(),
        method=method,
        headers={"Content-Type": "application/json", "X-Actor": "e2e-script"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _attr_label(url: str, code: str) -> str:
    return str(_scalar(url, "select label from cmdb.attr_def where code = %s order by class_id limit 1", code))


def test_e2e_an_administrator_puts_a_source_before_edits_by_hand(page: Page, base_url: str, demo_database: str) -> None:
    org = str(_scalar(demo_database, "select id from party.party where kind = 'organization' and name = 'Demo IT'"))
    code, made = _call(base_url, "POST", "/sources", {"code": "e2e-vc", "label": "E2E vCenter", "kind": "push",
                                                      "organization_id": org})  # fmt: skip
    assert code == 201, made

    page.goto("/ui/sources")
    page.get_by_role("link", name="Which source wins").click()
    expect(page.get_by_role("heading", level=1, name="Which source wins")).to_be_visible()
    priorities = page.locator("#source-priorities")
    expect(priorities.get_by_role("row", name=re.compile("^Edits by hand"))).to_contain_text("0")
    expect(priorities.get_by_role("row", name=re.compile("^E2E vCenter"))).to_contain_text("100")
    expect(page.get_by_text("No rules: the priority of each source holds for every field.")).to_be_visible()

    form = page.get_by_role("form", name="Rules of which source wins")
    form.get_by_role("button", name="Add a rule").click()
    form.locator("#wr-class-0").select_option("virtual_machine")
    form.locator("#wr-field-0").select_option(label="An attribute")
    form.get_by_label("Code of the attribute").fill("cpu_count")
    form.locator("#wr-source-0").select_option(label="Edits by hand")
    form.locator("#wr-priority-0").fill("200")
    form.get_by_role("button", name="Add a rule").click()
    form.locator("#wr-class-1").select_option("ci")
    form.locator("#wr-source-1").select_option(label="E2E vCenter")
    form.locator("#wr-priority-1").fill("150")
    # A wrong priority is named before anything is sent.
    form.locator("#wr-priority-1").fill("high")
    form.get_by_role("button", name="Save the rules").click()
    expect(form.get_by_role("alert")).to_contain_text("Rule 2: the priority is a whole number")
    form.locator("#wr-priority-1").fill("150")
    form.get_by_label("Reason").fill("e2e: vCenter knows the hardware")
    form.get_by_role("button", name="Save the rules").click()
    expect(form.get_by_role("status")).to_contain_text("The rules are saved")
    rules = page.locator("#winner-rules")
    expect(rules.get_by_role("row", name=re.compile("Edits by hand"))).to_contain_text("200")
    expect(rules.get_by_role("row", name=re.compile("E2E vCenter"))).to_contain_text("Every field")
    assert _scalar(demo_database, "select count(*) from recon.recon_rule") == 2
    page.reload()  # the saved rules come back, from the root class down
    expect(page.locator("#wr-class-0")).to_have_value("ci")
    expect(page.locator("#wr-attr-1")).to_have_value("cpu_count")


def test_e2e_an_edit_of_a_field_the_source_manages_is_refused(page: Page, base_url: str, demo_database: str) -> None:
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Item for an e2e test', gen_random_uuid(), null, 'ui')")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs) select k.id, %s, 'active', "
            b"'{\"cpu_count\": 4}'::jsonb from cmdb.ci_class k where k.code = 'virtual_machine' returning id",
            (VM,),
        ).fetchone()
        assert row is not None
        ci_id = str(row[0])
        # The claim the apply step of a vCenter run will write (step 4).
        conn.execute(
            b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value, observed_at) "
            b"select %s, 'attr:cpu_count', s.id, '16', now() from recon.source s where s.code = 'e2e-vc'",
            (ci_id,),
        )
    by_hand = "select actor from recon.ci_attr_claim where ci_id = %s and attr = 'name'"
    assert _scalar(demo_database, by_hand, ci_id) == "e2e"

    page.goto(f"/ui/cis/{ci_id}/edit")
    cpu = page.get_by_label(_attr_label(demo_database, "cpu_count"))
    expect(cpu).to_have_value("4")
    cpu.fill("12")
    page.get_by_label("Reason").fill("e2e: more CPUs")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("alert")).to_contain_text("managed by the source E2E vCenter")
    assert _scalar(demo_database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", ci_id) == "4"

    # Another field of the same item stays free.
    page.get_by_label("Name", exact=True).fill(VM + "-b")
    cpu.fill("4")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1, name=VM + "-b", exact=True)).to_be_visible()

    # Unlock (the button comes with the explain panel, step 5): the item takes the value of the source.
    code, panel = _call(base_url, "DELETE", f"/cis/{ci_id}/claims/attr:cpu_count")
    assert code == 200, panel
    page.reload()
    expect(page.get_by_role("definition").filter(has_text=re.compile(r"^\s*16\s*$"))).to_be_visible()
