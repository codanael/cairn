"""Phase 6, step 16: templates of items (roadmap 6.7, ADR 0063, migration 0071).

- A writer saves templates of the organizations it writes; only an administrator saves one for every organization; a
  read-only role saves none. The trigger refuses the same writes by SQL as `cairn_scoped`.
- A template follows the read scope of its organization: a unit sees the templates for everyone and its own, never
  those of another unit (list, one template, versions).
- The values are checked against the data model on save; a required attribute may be missing. A template whose model
  is gone later shows "needs a fix" and the list still opens.
- Using a template is the normal `POST /cis` with its values; the item gets every check of a new item.
- Every write keeps a version with its change set; a stale `row_version` is refused; the code and the class never
  change.
- The tables are in the schema `catalog` (the list of tables of `cmdb` does not change), with row level security,
  grants for `cairn_scoped` and no SECURITY DEFINER function.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, assert_no_leak, build, scalar, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "templates test"}
WHY = {"X-Change-Reason": "a template for new VMs"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("templates-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "templates")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def refused(reply: Answer, code: int, words: str) -> None:
    assert reply.status == code, (reply.status, reply.body)
    assert words in str(as_dict(reply.body)["detail"]), reply.body


def codes(reply: Answer) -> set[str]:
    items = ok(reply)["items"]
    assert isinstance(items, list)
    return {str(as_dict(x)["code"]) for x in items}


def stored(values: object) -> dict[str, object]:
    """The values of a template as set: the answer gives null for a value that is not set, and `{}` for no
    attributes."""
    return {k: v for k, v in as_dict(values).items() if v is not None and v != {}}


def _vm(name: str, org: str | None, **values: object) -> dict[str, object]:
    body: dict[str, object] = {"name": name, "class": "virtual_machine", "organization_id": org}
    body["values"] = values or {"lifecycle": "active", "criticality": "high", "attrs": {"os_family": "linux"}}
    return body


def _scoped(conn: psycopg.Connection[tuple[object, ...]], user: str, *roles: str) -> None:
    """Open a change set as a signed-in user would: with read isolation on, the transaction runs as cairn_scoped."""
    conn.execute(
        b"select cmdb.begin_change(%s, null, null, null, 'api', %s, %s::text[])", (user, f"sub-{user}", list(roles))
    )
    assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)


# --- Who saves which template ----------------------------------------------------------------------------------------


def test_a_writer_saves_templates_of_its_organization_and_an_admin_those_for_everyone(
    database: str, key: TestKey
) -> None:
    e = build(database)
    # Templates of virtual machines: operators make those since ADR 0066.
    alma = token(key, "alma", "operator")
    zelda = token(key, "zelda", "operator")
    rita = token(key, "rita", "rssi")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        mine = ok(await api("POST", "/templates", token=alma, body=_vm("Linux VM", e.retail), headers=WHY), 201)
        assert mine["code"] == "linux-vm" and mine["class"] == "virtual_machine" and mine["may_change"] is True
        assert mine["class_label"] == "Virtual machine" and mine["needs_fix"] is False and mine["problem"] is None
        assert as_dict(mine["organization"]) == {"id": e.retail, "name": "Alpha Retail"}
        assert stored(mine["values"]) == {"lifecycle": "active", "criticality": "high", "attrs": {"os_family": "linux"}}
        assert mine["row_version"] == 1 and mine["updated_by"] == "alma" and mine["product_model"] is None
        # The same name again: the next free code.
        again = ok(await api("POST", "/templates", token=alma, body=_vm("Linux VM", e.retail)), 201)
        assert again["code"] == "linux-vm-2"
        ok(await api("POST", "/templates", token=zelda, body=_vm("Zeta VM", e.health)), 201)
        # Another unit, every organization, a read-only role: refused.
        refused(await api("POST", "/templates", token=alma, body=_vm("Theirs", e.health)), 403, "write access")
        refused(await api("POST", "/templates", token=alma, body=_vm("All", None)), 403, "administrator")
        assert (await api("POST", "/templates", token=rita, body=_vm("Mine", e.retail))).status == 403
        common = ok(await api("POST", "/templates", token=admin, body=_vm("Standard VM", None)), 201)
        assert common["organization"] is None and common["may_change"] is True

        # Each unit sees the templates for everyone and its own; nothing of the other unit.
        assert codes(await api("GET", "/templates", token=alma)) == {"linux-vm", "linux-vm-2", "standard-vm"}
        assert codes(await api("GET", "/templates", token=zelda)) == {"zeta-vm", "standard-vm"}
        assert codes(await api("GET", "/templates", token=rita)) == {"standard-vm"}
        assert codes(await api("GET", "/templates", token=admin)) == {
            "linux-vm",
            "linux-vm-2",
            "zeta-vm",
            "standard-vm",
        }
        assert codes(await api("GET", "/templates?class=server", token=alma)) == set()
        for path in ("/templates", "/templates?class=virtual_machine", "/templates/zeta-vm", "/templates/linux-vm"):
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        assert (await api("GET", "/templates/zeta-vm", token=alma)).status == 404
        listed = ok(await api("GET", "/templates", token=alma))
        common_seen = next(as_dict(t) for t in listed["items"] if as_dict(t)["code"] == "standard-vm")  # type: ignore[attr-defined]
        assert common_seen["may_change"] is False

        # Changes and deletes: the same rules, on the old row and on the new organization.
        refused(await api("PATCH", "/templates/standard-vm", token=alma, body={"name": "x"}), 403, "administrator")
        refused(await api("DELETE", "/templates/standard-vm", token=alma), 403, "administrator")
        assert (await api("PATCH", "/templates/zeta-vm", token=alma, body={"name": "x"})).status == 404
        assert (await api("DELETE", "/templates/zeta-vm", token=alma)).status == 404
        refused(
            await api("PATCH", "/templates/linux-vm", token=alma, body={"organization_id": None}), 403, "administrator"
        )
        refused(
            await api("PATCH", "/templates/linux-vm", token=alma, body={"organization_id": e.health}),
            403,
            "write access",
        )
        changed = ok(
            await api(
                "PATCH", "/templates/linux-vm", token=alma, body={"description": "For the shop", "row_version": 1}
            )
        )
        assert changed["row_version"] == 2 and changed["description"] == "For the shop"
        assert changed["values"] == mine["values"]
        refused(await api("PATCH", "/templates/linux-vm", token=alma, body={"name": "y", "row_version": 1}), 409, "")
        assert (await api("DELETE", "/templates/linux-vm-2", token=alma)).status == 204
        assert (await api("GET", "/templates/linux-vm-2", token=alma)).status == 404
        # An administrator moves a template to another unit: it leaves the list of the first one.
        ok(await api("PATCH", "/templates/linux-vm", token=admin, body={"organization_id": e.health}))
        assert codes(await api("GET", "/templates", token=alma)) == {"standard-vm"}

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_right_to_create_items_of_the_class_is_needed(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner", "operator")  # VMs through operator, applications (ADR 0066)

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/templates", token=alma, body=_vm("Retail VM", e.retail)), 201)
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('olga', 'no more VMs by operators')")
            conn.execute(
                b"insert into rights.class_right (role, class_id, action, allowed) "
                b"select 'operator', id, 'create', false from cmdb.ci_class where code = 'virtual_machine'"
            )
        refused(await api("POST", "/templates", token=alma, body=_vm("Other VM", e.retail)), 403, "Virtual machine")
        assert ok(await api("GET", "/templates/retail-vm", token=alma))["may_change"] is False
        refused(await api("PATCH", "/templates/retail-vm", token=alma, body={"name": "x"}), 403, "Virtual machine")
        app = {"name": "Retail app", "class": "application", "organization_id": e.retail}
        ok(await api("POST", "/templates", token=alma, body=app), 201)

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_trigger_refuses_the_same_writes_by_sql_as_a_scoped_caller(database: str) -> None:
    e = build(database)
    with psycopg.connect(database) as conn:
        _scoped(conn, "alma", "product-owner")
        insert = (
            b"insert into catalog.ci_template (code, name, class_id, org_id, updated_by) "
            b"select %s, %s, id, %s, '' from cmdb.ci_class where code = 'application'"
        )
        conn.execute(insert, ("mine", "Mine", e.retail))
        for org, words in ((e.health, "write access"), (None, "administrator")):
            with pytest.raises(psycopg.Error, match=words), conn.transaction():
                conn.execute(insert, ("other", "Other", org))
        # A version only from the trigger.
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute(
                b"insert into catalog.ci_template_history (change_set_id, template_id, code, op, org_id, snapshot)"
                b" values (cmdb.current_change_set(), 1, 'fake', 'I', %s, '{}')",
                (e.retail,),
            )
        # Read-only role: nothing.
        conn.rollback()
        _scoped(conn, "rita", "rssi")
        with pytest.raises(psycopg.Error, match="may not change templates"):
            conn.execute(insert, ("rita", "Rita", e.retail))


# --- The values ------------------------------------------------------------------------------------------------------


def test_the_values_are_checked_against_the_data_model(database: str) -> None:
    async def scenario(api: Api) -> None:
        maker = ok(await api("POST", "/manufacturers", body={"name": "Tmpl Systems"}, headers=ADMIN), 201)
        hardware = ok(
            await api(
                "POST",
                "/product-models",
                body={"manufacturer_id": maker["id"], "name": "Box 9", "kind": "hardware"},
                headers=ADMIN,
            ),
            201,
        )
        appliance = ok(
            await api(
                "POST",
                "/product-models",
                body={"manufacturer_id": maker["id"], "name": "Virtual box", "kind": "appliance"},
                headers=ADMIN,
            ),
            201,
        )
        bad = [
            ({"name": "x", "class": "no_such_class"}, "unknown class"),
            ({"name": "x", "class": "host"}, "abstract"),
            (_vm("x", None, lifecycle="flying"), "unknown lifecycle state"),
            (_vm("x", None, attrs={"colour": "red"}), "does not define attribute"),
            (_vm("x", None, attrs={"cpu_count": "four"}), "cpu_count (expected int)"),
            (_vm("x", None, attrs={"os_family": "plan9"}), "os_family"),
            (_vm("x", None, product_model_id=hardware["id"]), "cannot be the product model"),
            (_vm("x", None, product_model_id="019b0000-0000-7000-8000-000000000000"), "unknown product model"),
        ]
        for body, words in bad:
            refused(await api("POST", "/templates", body=body, headers=ADMIN), 422, words)
        assert (await api("POST", "/templates", body=_vm("x", None, criticality="huge"), headers=ADMIN)).status == 422
        assert (await api("POST", "/templates", body=_vm("x", None, colour="red"), headers=ADMIN)).status == 422

        # Good values, with a model; a required attribute may be missing.
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('olga', 'a required attribute')")
            conn.execute(
                b"insert into cmdb.attr_def (class_id, code, label, data_type, is_required) "
                b"select id, 'licence_ref', 'Licence', 'string', true from cmdb.ci_class where code = 'software'"
            )
        ok(await api("POST", "/templates", body={"name": "Tool", "class": "software"}, headers=ADMIN), 201)
        good = _vm("Appliance VM", None, lifecycle="planned", criticality="low", product_model_id=appliance["id"],
                   attrs={"cpu_count": 4, "memory_mb": 8192, "os_family": "linux", "fqdn": None})  # fmt: skip
        saved = ok(await api("POST", "/templates", body=good, headers=ADMIN), 201)
        assert stored(saved["values"]) == {
            "lifecycle": "planned",
            "criticality": "low",
            "product_model_id": appliance["id"],
            "attrs": {"cpu_count": 4, "memory_mb": 8192, "os_family": "linux"},
        }
        assert as_dict(saved["product_model"])["name"] == "Virtual box" and saved["os_model"] is None

        # Using it is the normal create, with every check of a new item.
        values = stored(saved["values"])
        item = ok(await api("POST", "/cis", body={"class": "virtual_machine", "name": "vm-from-template", **values},
                            headers=ADMIN), 201)  # fmt: skip
        assert item["lifecycle"] == "planned" and item["criticality"] == "low"
        assert as_dict(item["product_model"])["id"] == appliance["id"] and as_dict(item["attrs"])["cpu_count"] == 4
        # A template is not an item.
        listed = ok(await api("GET", "/cis?class=virtual_machine&limit=200"))
        assert {as_dict(i)["name"] for i in listed["items"]} == {"vm-from-template"}  # type: ignore[attr-defined]

        # The model changes: the template stays, marked; the list still opens.
        ok(await api("PATCH", f"/cis/{item['id']}", body={"product_model_id": None}, headers=ADMIN))
        assert (await api("DELETE", f"/product-models/{appliance['id']}", headers=ADMIN)).status == 204
        broken = ok(await api("GET", "/templates/appliance-vm"))
        assert broken["needs_fix"] is True and broken["problem"] == "unknown product model"
        assert broken["product_model"] is None
        assert ok(await api("GET", "/templates"))["total"] == 2
        # New values must fit again: one that keeps the lost model is refused.
        stale = {**values, "criticality": "high"}
        refused(await api("PATCH", "/templates/appliance-vm", body={"values": stale}, headers=ADMIN), 422, "unknown")
        fixed = ok(
            await api("PATCH", "/templates/appliance-vm", body={"values": {"lifecycle": "planned"}}, headers=ADMIN)
        )
        assert fixed["needs_fix"] is False and stored(fixed["values"]) == {"lifecycle": "planned"}
        ok(await api("PATCH", "/templates/appliance-vm", body={"name": "Renamed"}, headers=ADMIN))
        assert ok(await api("GET", "/templates/appliance-vm"))["name"] == "Renamed"

    run(Settings(database_url=database), scenario)


def test_hostile_names_and_values_are_safe(database: str) -> None:
    async def scenario(api: Api) -> None:
        for name in ("'; drop table catalog.ci_template; --", "Ünïcödé — été", "%(code)s"):
            saved = ok(await api("POST", "/templates", body=_vm(name, None), headers=ADMIN), 201)
            assert saved["name"] == name
        assert ok(await api("GET", "/templates"))["total"] == 3
        assert (await api("POST", "/templates", body=_vm("a\u0000b", None), headers=ADMIN)).status == 422
        assert (await api("POST", "/templates", body=_vm("   ", None), headers=ADMIN)).status == 422
        nul = _vm("nul", None, attrs={"fqdn": "a\u0000b"})
        assert (await api("POST", "/templates", body=nul, headers=ADMIN)).status == 422
        assert (await api("GET", "/templates/NOT-A-CODE")).status == 422

    run(Settings(database_url=database), scenario)
    assert scalar(database, "select count(*) from catalog.ci_template") == 3


# --- History and the schema ------------------------------------------------------------------------------------------


def test_every_write_keeps_a_version_with_its_change_set_and_versions_follow_the_read_scope(
    database: str, key: TestKey
) -> None:
    e = build(database)
    # Templates of virtual machines: operators make those since ADR 0066.
    alma = token(key, "alma", "operator")
    zelda = token(key, "zelda", "operator")

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/templates", token=alma, body=_vm("Alpha VM", e.retail), headers=WHY), 201)
        ok(await api("PATCH", "/templates/alpha-vm", token=alma, body={"name": "Alpha VM 2"}))
        assert (await api("DELETE", "/templates/alpha-vm", token=alma, headers=WHY)).status == 204
        ok(await api("POST", "/templates", token=zelda, body=_vm("Zeta VM", e.health)), 201)

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select h.op, h.snapshot ->> 'name', c.actor, c.reason from catalog.ci_template_history h "
            b"join cmdb.change_set c on c.id = h.change_set_id where h.code = 'alpha-vm' order by h.id"
        ).fetchall()
        assert rows == [
            ("I", "Alpha VM", "alma", "a template for new VMs"),
            ("U", "Alpha VM 2", "alma", None),
            ("D", "Alpha VM 2", "alma", "a template for new VMs"),
        ]
        _scoped(conn, "alma", "product-owner")
        seen = {r[0] for r in conn.execute(b"select code from catalog.ci_template_history").fetchall()}
        assert seen == {"alpha-vm"}


def test_the_tables_are_in_catalog_with_row_level_security_and_no_definer(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select c.relname, c.relrowsecurity, has_table_privilege('cairn_scoped', c.oid, 'select') "
            b"from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'catalog' and c.relname like 'ci_template%%' and c.relkind = 'r' order by 1"
        ).fetchall()
        assert rows == [("ci_template", True, True), ("ci_template_history", True, True)]
        assert conn.execute(
            b"select count(*) from information_schema.tables where table_schema = 'cmdb' "
            b"and table_name like '%%template%%'"
        ).fetchone() == (0,)
        definers = conn.execute(
            b"select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'catalog' and p.prosecdef"
        ).fetchone()
        assert definers == (0,)
    # Without a change set, nothing is written.
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error, match="no change set"):
        conn.execute(
            b"insert into catalog.ci_template (code, name, class_id, updated_by) "
            b"select 'x', 'x', id, '' from cmdb.ci_class where code = 'application'"
        )


def test_the_code_and_the_class_never_change(database: str) -> None:
    async def scenario(api: Api) -> None:
        ok(await api("POST", "/templates", body=_vm("Fixed", None), headers=ADMIN), 201)

    run(Settings(database_url=database), scenario)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        for change in (
            b"update catalog.ci_template set code = 'other'",
            b"update catalog.ci_template set class_id = (select id from cmdb.ci_class where code = 'server')",
        ):
            with pytest.raises(psycopg.Error, match="never change"), conn.transaction():
                conn.execute(change)


def test_a_template_of_an_unknown_or_inactive_organization_is_refused(database: str) -> None:
    e: Estate = build(database, isolated=False)

    async def scenario(api: Api) -> None:
        refused(
            await api("POST", "/templates", body=_vm("x", "019b0000-0000-7000-8000-000000000000"), headers=ADMIN),
            422,
            "organization",
        )
        ok(await api("POST", "/templates", body=_vm("Shop VM", e.retail), headers=ADMIN), 201)

    run(Settings(database_url=database), scenario)


def test_the_demo_showcase_has_templates_for_every_organization(database: str) -> None:
    assert demo.load(database, showcase=True) > 0
    demo.load(database, showcase=True)  # a second load adds no template
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select t.name, t.org_id, k.code from catalog.ci_template t join cmdb.ci_class k on k.id = t.class_id "
            b"order by t.name"
        ).fetchall()
    assert rows == [
        ("demo-business-application", None, "application"),
        ("demo-linux-vm", None, "virtual_machine"),
    ]


def test_a_template_keeps_no_reference_to_an_item(database: str) -> None:
    """The id of an item in a template would be shown to every reader of the template, also those who may not read
    that item (a template for every organization is read by all): a value of an attribute of type ci_ref is refused,
    for every organization and for one."""
    e: Estate = build(database, isolated=False)

    async def scenario(api: Api) -> None:
        attribute = {"code": "backup_host", "label": "Backup host", "data_type": "ci_ref", "ref_class": "server"}
        ok(await api("POST", "/metamodel/classes/virtual_machine/attributes", body=attribute, headers=ADMIN), 201)
        server = ok(await api("POST", "/cis", body={"class": "server", "name": "tmpl-backup-01"}, headers=ADMIN), 201)
        for org in (None, e.retail):
            body = _vm("With a reference", org, attrs={"cpu_count": 2, "backup_host": server["id"]})
            refused(await api("POST", "/templates", body=body, headers=ADMIN), 422, "no reference to an item")
        saved = ok(
            await api("POST", "/templates", body=_vm("Without", None, attrs={"cpu_count": 2}), headers=ADMIN), 201
        )
        bad = {"values": {"attrs": {"backup_host": server["id"]}}}
        refused(await api("PATCH", f"/templates/{saved['code']}", body=bad, headers=ADMIN), 422, "backup_host")

    run(Settings(database_url=database), scenario)
    assert (
        scalar(database, "select count(*) from catalog.ci_template where item_values -> 'attrs' ? 'backup_host'") == 0
    )


def test_deleting_a_class_deletes_its_templates_and_keeps_their_versions(database: str) -> None:
    async def scenario(api: Api) -> None:
        box = {"code": "tmpl_box", "label": "Template box", "parent": "ci"}
        ok(await api("POST", "/metamodel/classes", body=box, headers=ADMIN), 201)
        ok(await api("POST", "/templates", body={"name": "Box", "class": "tmpl_box"}, headers=ADMIN), 201)
        assert (await api("DELETE", "/metamodel/classes/tmpl_box", headers=ADMIN)).status == 204
        assert (await api("GET", "/templates/box")).status == 404

    run(Settings(database_url=database), scenario)
    assert scalar(database, "select count(*) from catalog.ci_template") == 0
    assert (
        scalar(database, "select string_agg(op, '' order by id) from catalog.ci_template_history where code = 'box'")
        == "ID"
    )
