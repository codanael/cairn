"""End-to-end UI tests of the "Sources" section of the item page (roadmap 4.2, part 2, ADR 0030, migration 0036).

The harness of tests/test_e2e_sign_in.py (the app in oidc mode, a stub issuer, a browser that may reach only the app
and the issuer), so that an administrator and a reader who only reads can sign in. One more user: `ada`, an
administrator. The claim and the record of the source are written in SQL, as the apply step of a run writes them.
The tests run in order: the administrator sees where each value comes from and the claims that lost; unlocks a field
set by hand and the item takes the value of the source; a reader sees the sources without Unlock and raw record.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import re
from collections.abc import Iterator

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

VM = "e2e-explain-vm"
PAYLOAD_MARK = "folder /DC1/vm/e2e-secret"


@pytest.fixture(scope="module", autouse=True)
def admin_user() -> Iterator[None]:
    """`ada`, an administrator, for the stub issuer of this module only."""
    USERS["ada"] = User("sub-ada", "ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["ada"]


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


@pytest.fixture(scope="module")
def vm(demo_database: str) -> str:
    """A virtual machine with 4 CPUs set by hand by `olga`; the source E2E vCenter says 16 and has a record of it."""
    with psycopg.connect(demo_database) as conn:
        org = conn.execute(b"select id from party.party where kind = 'organization' and name = 'Demo IT'").fetchone()
        assert org is not None
        conn.execute(b"select cmdb.begin_change('e2e setup')")
        conn.execute(
            b"insert into recon.source (code, label, kind, org_id) values ('e2e-vc', 'E2E vCenter', 'push', %s)",
            (org[0],),
        )
        conn.commit()
        conn.execute(b"select cmdb.begin_change('olga', 'Item for an e2e test', gen_random_uuid(), null, 'ui')")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id) select k.id, %s, 'active', "
            b"'{\"cpu_count\": 4}'::jsonb, %s from cmdb.ci_class k where k.code = 'virtual_machine' returning id",
            (VM, org[0]),
        ).fetchone()
        assert row is not None
        ci_id = str(row[0])
        conn.commit()
        run = conn.execute(
            b"insert into recon.run (source_id, state, run_as_roles, started_by) "
            b"select s.id, 'done', '{importer}', 'e2e' from recon.source s where s.code = 'e2e-vc' returning id"
        ).fetchone()
        assert run is not None
        payload = json.dumps({"name": VM, "numCpu": 16, "folder": PAYLOAD_MARK})
        conn.execute(
            b"insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash, "
            b"first_seen_run, last_seen_run, last_changed_run, status, ci_id, matched_by) "
            b"select s.id, 'vm', 'vm-1042', %s::jsonb, sha256(%s::bytea), %s, %s, %s, 'matched', %s, 'name' "
            b"from recon.source s where s.code = 'e2e-vc'",
            (payload, payload.encode(), run[0], run[0], run[0], ci_id),
        )
        # The claim the apply step of the run writes: manual (0) beats the source (100), so 4 stays.
        conn.execute(
            b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value, observed_at, run_id) "
            b"select %s, 'attr:cpu_count', s.id, '16', now(), %s from recon.source s where s.code = 'e2e-vc'",
            (ci_id, run[0]),
        )
    return ci_id


def _cpu_label(url: str) -> str:
    return str(_scalar(url, "select label from cmdb.attr_def where code = 'cpu_count' order by class_id limit 1"))


def test_e2e_a_field_shows_its_source_and_the_claims_that_lost(
    page: Page, base_url: str, demo_database: str, vm: str
) -> None:
    sign_in_as(page, base_url, "ada")
    page.goto(f"/ui/cis/{vm}?tab=all")  # changed for UX plan U11: the page of before is the tab "All sections"
    expect(page.get_by_role("heading", level=1, name=VM)).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Sources")).to_be_visible()
    fields = page.locator("#field-sources")
    cpu = fields.locator("#src-attr-cpu_count")
    expect(cpu).to_contain_text("4")
    expect(cpu).to_contain_text("Set by hand by olga")
    # The winner first; the claims that lost on demand.
    lost = page.locator("#lost-attr-cpu_count")
    expect(lost).to_have_count(0)
    cpu.get_by_role("button", name=f"Other claims of {_cpu_label(demo_database)}").click()
    expect(lost.get_by_role("row", name=re.compile("^E2E vCenter"))).to_contain_text("16")
    expect(lost).to_contain_text("priority 100 against 0")

    records = page.locator("#source-records")
    expect(records.get_by_role("row", name=re.compile("E2E vCenter"))).to_contain_text("vm-1042")
    expect(page.get_by_text(PAYLOAD_MARK)).to_have_count(0)
    records.get_by_role("button", name="Raw record vm-1042").click()
    expect(page.locator("pre")).to_contain_text(PAYLOAD_MARK)

    # The edit form marks the field and names the value of the source.
    page.goto(f"/ui/cis/{vm}/edit")
    expect(page.locator("#m-attr-cpu_count")).to_contain_text("Set by hand by olga")
    expect(page.locator("#m-attr-cpu_count")).to_contain_text("E2E vCenter gives 16")


def test_e2e_unlock_gives_the_field_the_value_of_the_source(
    page: Page, base_url: str, demo_database: str, vm: str
) -> None:
    sign_in_as(page, base_url, "ada")
    page.goto(f"/ui/cis/{vm}?tab=all")  # changed for UX plan U11: the page of before is the tab "All sections"
    label = _cpu_label(demo_database)
    page.locator("#src-attr-cpu_count").get_by_role("button", name=f"Unlock {label}").click()
    form = page.get_by_role("form", name=f"Unlock {label}?")
    expect(form).to_contain_text("The value of E2E vCenter replaces it: 16.")
    form.get_by_label("Reason").fill("e2e: vCenter knows the CPUs")
    form.get_by_role("button", name="Unlock").click()
    expect(page.get_by_role("status").filter(has_text="is unlocked")).to_contain_text("Its value: 16.")
    cpu = page.locator("#src-attr-cpu_count")
    expect(cpu).to_contain_text("E2E vCenter")
    expect(cpu.get_by_role("button", name=f"Unlock {label}")).to_have_count(0)
    assert _scalar(demo_database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", vm) == "16"
    # The page shows the new value and the change in the history.
    expect(page.get_by_role("definition").filter(has_text=re.compile(r"^\s*16\s*$"))).to_be_visible()
    expect(page.get_by_role("cell", name="e2e: vCenter knows the CPUs")).to_be_visible()


def test_e2e_a_reader_sees_no_unlock_and_no_raw_record(page: Page, base_url: str, vm: str) -> None:
    sign_in_as(page, base_url, "rita")
    expect(page.get_by_role("banner")).to_contain_text("Rita Reader")
    page.goto(f"/ui/cis/{vm}?tab=all")  # changed for UX plan U11: the page of before is the tab "All sections"
    expect(page.get_by_role("heading", level=2, name="Sources")).to_be_visible()
    name = page.locator("#src-name")
    expect(name).to_contain_text("Set by hand by olga")
    expect(page.locator("#source-records")).to_contain_text("vm-1042")
    expect(page.get_by_role("button", name=re.compile(r"^Unlock "))).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile(r"^Raw record"))).to_have_count(0)
    expect(page.get_by_text(PAYLOAD_MARK)).to_have_count(0)
