"""Tenancy, step 1 (ADR 0017): every CI belongs to one organization of the party tree.

The owner is required and must be an active organization; a CI written without one gets the default organization
("IT department", created when needed). An organization that owns CIs cannot be deactivated. A change of owner is a
version in the history. The CSV import takes an optional `organization` column, and the list of CIs filters by
organization, with or without its sub-organizations.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import shutil
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from cairn.cmdb import csv_rows
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run

ACTOR = {"X-Actor": "olga", "X-Change-Reason": "tenancy test"}
NOWHERE = "00000000-0000-4000-8000-000000000000"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("tenancy-key-1")


def _new_database(postgres: Postgres) -> str:
    name = f"tenancy_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    return f"{base}&dbname={name}"


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    url = _new_database(postgres)
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, reply.body
    return as_dict(reply.body)


def detail(reply: Answer) -> object:
    return as_dict(reply.body).get("detail")


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


async def org(api: Api, name: str, parent: object = None) -> str:
    body = ok(await api("POST", "/organizations", body={"name": name, "parent_id": parent}, headers=ACTOR), 201)
    return str(body["id"])


async def make(api: Api, name: str, organization: str | None = None, cls: str = "application") -> dict[str, object]:
    body: dict[str, object] = {"class": cls, "name": name}
    if organization is not None:
        body["organization_id"] = organization
    return ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)


def first(page: dict[str, object]) -> dict[str, object]:
    found = page["items"]
    assert isinstance(found, list) and found
    return as_dict(found[0])


def names(page: dict[str, object]) -> list[object]:
    found = page["items"]
    assert isinstance(found, list)
    return [as_dict(i)["name"] for i in found]


# --- AC1: the default organization ---------------------------------------------------------------------------------


def test_ac1_a_ci_without_an_organization_gets_the_default_one(database: str) -> None:
    async def scenario(api: Api) -> None:
        tree = await api("GET", "/organizations/tree")
        assert tree.body == []  # nothing is created before a CI needs it
        first = await make(api, "app-one")
        assert first["organization_name"] == "IT department"
        default = first["organization_id"]
        assert ok(await api("GET", f"/cis/{first['id']}"))["organization_id"] == default
        second = await make(api, "app-two")
        assert second["organization_id"] == default  # created once
        nodes = await api("GET", "/organizations/tree")
        assert isinstance(nodes.body, list)
        assert [as_dict(n)["name"] for n in nodes.body] == ["IT department"]
        # Its creation is in its history, with the change set of the CI that needed it.
        versions = await api("GET", f"/parties/{default}/history")
        assert isinstance(versions.body, list) and len(versions.body) == 1
        assert as_dict(as_dict(versions.body[0])["change_set"])["actor"] == "olga"

    run(open_mode(database), scenario)
    # An insert in SQL without an owner, as the existing scripts do, gets the default too.
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('sql', 'test', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.ci (class_id, name) select id, 'app-sql' from cmdb.ci_class where code = 'application'"
        )
    owners = scalar(database, "select count(distinct org_id) from cmdb.ci where org_id is not null")
    assert owners == 1
    assert (
        scalar(
            database,
            "select data_type from information_schema.columns where table_schema = 'cmdb' "
            "and table_name = 'ci' and column_name = 'org_id'",
        )
        == "uuid"
    )


def test_ac1_an_existing_it_department_becomes_the_default(database: str) -> None:
    async def scenario(api: Api) -> None:
        group = await org(api, "Group")
        await org(api, "IT department", group)  # not a root: not taken
        it = await org(api, "it department")
        assert (await make(api, "app-one"))["organization_id"] == it

    run(open_mode(database), scenario)


def test_ac1_a_product_owner_may_cause_the_creation_of_the_default(database: str, key: TestKey) -> None:
    owner = mint(key, claims(realm_access={"roles": ["product-owner"]}, preferred_username="ana", sub="sub-ana"))

    async def scenario(api: Api) -> None:
        reply = await api("POST", "/cis", token=owner, body={"class": "application", "name": "app-po"})
        assert ok(reply, 201)["organization_name"] == "IT department"
        # The product owner still may not write organizations themselves.
        reply = await api("POST", "/organizations", token=owner, body={"name": "Sales"})
        assert reply.status == 403

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac1_existing_cis_get_the_default_organization_from_the_migration(postgres: Postgres, tmp_path: Path) -> None:
    url = _new_database(postgres)
    before = tmp_path / "migrations"
    before.mkdir()
    for version, path in migrate.discover():
        if version < "0014":
            shutil.copy(path, before / path.name)
    assert migrate.migrate(url, before)
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('sql', 'before 0014', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.ci (class_id, name) select id, 'app-old' from cmdb.ci_class where code = 'application'"
        )
    assert migrate.migrate(url) == ["0014"]
    owner = scalar(
        url,
        "select o.name from cmdb.ci c join party.organization_info o on o.id = c.org_id where c.name = 'app-old'",
    )
    assert owner == "IT department"
    assert (
        scalar(url, "select count(*) from cmdb.ci_history h join cmdb.ci c on c.id = h.ci_id where c.name = 'app-old'")
        == 1
    )  # no version written for the backfill
    assert scalar(url, "select origin from cmdb.change_set order by id desc limit 1") == "job"


# --- AC2: an active organization is required -----------------------------------------------------------------------


def test_ac2_the_owner_must_be_an_active_organization(database: str) -> None:
    async def scenario(api: Api) -> None:
        sales = await org(api, "Sales")
        old = await org(api, "Old unit")
        team = ok(await api("POST", "/teams", body={"name": "Ops", "organization_id": sales}, headers=ACTOR), 201)
        assert (await api("DELETE", f"/organizations/{old}", headers=ACTOR)).status == 204

        body = {"class": "application", "name": "app-x"}
        reply = await api("POST", "/cis", body={**body, "organization_id": NOWHERE}, headers=ACTOR)
        assert reply.status == 422 and detail(reply) == "unknown organization"
        reply = await api("POST", "/cis", body={**body, "organization_id": team["id"]}, headers=ACTOR)
        assert reply.status == 422 and "not to a team or a person" in str(detail(reply))
        reply = await api("POST", "/cis", body={**body, "organization_id": old}, headers=ACTOR)
        assert reply.status == 422 and detail(reply) == "the organization is inactive"

        ci = await make(api, "app-x", sales)
        assert ci["organization_id"] == sales and ci["organization_name"] == "Sales"
        reply = await api("PATCH", f"/cis/{ci['id']}", body={"organization_id": old}, headers=ACTOR)
        assert reply.status == 422 and detail(reply) == "the organization is inactive"

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('sql', 'test', gen_random_uuid(), null)")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(b"update cmdb.ci set org_id = null where name = 'app-x'")
    assert caught.value.sqlstate == "CMD01"


# --- AC3: history of moves -----------------------------------------------------------------------------------------


def test_ac3_a_move_to_another_organization_is_a_version_with_names(database: str) -> None:
    async def scenario(api: Api) -> None:
        sales = await org(api, "Sales")
        retail = await org(api, "Retail")
        ci = await make(api, "app-moving", sales)
        moved = await api(
            "PATCH",
            f"/cis/{ci['id']}",
            body={"organization_id": retail, "row_version": ci["row_version"]},
            headers={"X-Actor": "olga", "X-Change-Reason": "Retail takes it over"},
        )
        assert ok(moved)["organization_name"] == "Retail" and ok(moved)["row_version"] == 2
        reply = await api("GET", f"/cis/{ci['id']}/history")
        assert isinstance(reply.body, list)
        versions = [as_dict(v) for v in reply.body]
        assert as_dict(versions[0]["diff"])["org_id"] == [None, sales]
        assert as_dict(versions[1]["diff"]) == {"org_id": [sales, retail]}
        assert as_dict(versions[1]["refs"]) == {sales: "Sales", retail: "Retail"}
        assert as_dict(versions[1]["change_set"])["reason"] == "Retail takes it over"

    run(open_mode(database), scenario)
    snapshot = scalar(
        database,
        "select h.snapshot ->> 'org_id' from cmdb.ci_history h join cmdb.ci c on c.id = h.ci_id "
        "where c.name = 'app-moving' and h.valid_to = 'infinity'",
    )
    assert snapshot == scalar(database, "select org_id::text from cmdb.ci where name = 'app-moving'")


# --- AC4: an organization with CIs stays active ---------------------------------------------------------------------


def test_ac4_an_organization_that_owns_cis_cannot_be_deactivated(database: str) -> None:
    async def scenario(api: Api) -> None:
        sales = await org(api, "Sales")
        retail = await org(api, "Retail")
        ci = await make(api, "app-held", sales)
        reply = await api("DELETE", f"/organizations/{sales}", headers=ACTOR)
        assert reply.status == 422 and "still owns configuration items" in str(detail(reply))
        reply = await api("PATCH", f"/organizations/{sales}", body={"active": False}, headers=ACTOR)
        assert reply.status == 422

        ok(await api("PATCH", f"/cis/{ci['id']}", body={"organization_id": retail}, headers=ACTOR))
        assert (await api("DELETE", f"/organizations/{sales}", headers=ACTOR)).status == 204

        # A deleted CI does not keep its organization active.
        assert (await api("DELETE", f"/cis/{ci['id']}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/organizations/{retail}", headers=ACTOR)).status == 204

        # The default owner of new CIs cannot be deactivated, even without CIs of its own.
        other = await make(api, "app-default")
        default = str(other["organization_id"])
        ok(await api("PATCH", f"/cis/{other['id']}", body={"organization_id": await org(api, "Ops")}, headers=ACTOR))
        reply = await api("DELETE", f"/organizations/{default}", headers=ACTOR)
        assert reply.status == 422 and "default owner" in str(detail(reply))

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:  # nor deleted in SQL while CIs (even deleted ones) name it
        conn.execute(b"select cmdb.begin_change('sql', 'test', gen_random_uuid(), null)")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(b"delete from party.party where name = 'Retail'")
    assert caught.value.sqlstate == "CMD01"


# --- AC5: CSV import -------------------------------------------------------------------------------------------------


def test_ac5_reading_keeps_the_organization_column_apart_from_the_attributes() -> None:
    found = csv_rows.ci_rows(csv_rows.read("class,name,organization,fqdn\nserver,web01, Group/Retail ,w\n"))
    assert found[0]["organization"] == "Group/Retail"
    assert found[0]["attrs"] == {"fqdn": "w"}
    assert csv_rows.ci_rows(csv_rows.read("class,name\nserver,web01\n"))[0]["organization"] == ""


def _rows(reply: Answer) -> dict[object, dict[str, object]]:
    found = as_dict(reply.body)["rows"]
    assert isinstance(found, list)
    return {as_dict(r)["line"]: as_dict(r) for r in found}


def test_ac5_csv_rows_name_their_organization_by_name_or_path(database: str) -> None:
    async def scenario(api: Api) -> None:
        group = await org(api, "Group")
        retail = await org(api, "Retail", group)
        energy = await org(api, "Energy", group)
        await org(api, "Shop", retail)
        await org(api, "Shop", energy)
        csv = (
            "class,name,organization\n"
            "application,app-a,Retail\n"  # 2: by name
            "application,app-b, group / energy / shop \n"  # 3: by path, spaces and case ignored
            "application,app-c,\n"  # 4: empty: the default
            "application,app-d,Shop\n"  # 5: two organizations have this name
            "application,app-e,Nowhere\n"  # 6: unknown
        )
        check = _rows(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        assert check[2]["action"] == "create" and check[3]["action"] == "create" and check[4]["action"] == "create"
        assert '2 active organizations are named "Shop"' in str(check[5]["messages"])
        assert check[6]["messages"] == ['unknown organization "Nowhere"']

        good = "".join(csv.splitlines(keepends=True)[:4])
        reply = await api("POST", "/imports/cis?apply=true", body=good, headers=ACTOR)
        assert ok(reply)["created"] == 3
        page = ok(await api("GET", f"/cis?organization={retail}"))
        assert names(page) == ["app-a"]
        page = ok(await api("GET", f"/cis?organization={energy}&include_sub_organizations=true"))
        assert names(page) == ["app-b"]
        default = ok(await api("GET", "/cis?q=app-c"))
        assert first(default)["organization_name"] == "IT department"

        # Moving an item is an update; an empty cell keeps the owner; the old column set still works.
        reply = await api(
            "POST", "/imports/cis?apply=true", body="class,name,organization\napplication,app-a,Energy\n", headers=ACTOR
        )
        assert ok(reply)["updated"] == 1
        reply = await api("POST", "/imports/cis?apply=true", body="class,name\napplication,app-a\n", headers=ACTOR)
        assert ok(reply)["unchanged"] == 1
        assert names(ok(await api("GET", f"/cis?organization={energy}"))) == ["app-a"]

    run(open_mode(database), scenario)


# --- AC6: the list filters by organization -------------------------------------------------------------------------


def test_ac6_the_list_filters_by_organization_with_or_without_its_subtree(database: str) -> None:
    async def scenario(api: Api) -> None:
        group = await org(api, "Group")
        retail = await org(api, "Retail", group)
        shops = await org(api, "Shops", retail)
        await make(api, "app-group", group)
        await make(api, "app-retail", retail)
        await make(api, "app-shop", shops)
        await make(api, "app-default")

        assert names(ok(await api("GET", f"/cis?organization={retail}"))) == ["app-retail"]
        page = ok(await api("GET", f"/cis?organization={retail}&include_sub_organizations=true"))
        assert names(page) == ["app-retail", "app-shop"] and page["total"] == 2
        page = ok(await api("GET", f"/cis?organization={group}&include_sub_organizations=true&q=shop"))
        assert names(page) == ["app-shop"]
        item = first(ok(await api("GET", f"/cis?organization={shops}")))
        assert item["organization_id"] == shops and item["organization_name"] == "Shops"
        assert len(names(ok(await api("GET", "/cis")))) == 4

        reply = await api("GET", f"/cis?organization={NOWHERE}")
        assert reply.status == 422 and detail(reply) == "unknown organization"
        reply = await api("GET", f"/cis?organization={NOWHERE}&include_sub_organizations=true")
        assert reply.status == 422
        reply = await api("GET", "/cis?class=nothing")
        assert reply.status == 422 and detail(reply) == "unknown class"

    run(open_mode(database), scenario)


# --- AC7: demo data --------------------------------------------------------------------------------------------------


def test_ac7_the_demo_spreads_cis_over_business_units_and_the_it_department(database: str) -> None:
    assert demo.load(database) > 0
    owners = scalar(
        database,
        "select string_agg(distinct o.name, ',' order by o.name) from cmdb.ci c "
        "join party.organization_info o on o.id = c.org_id",
    )
    assert str(owners).split(",") == ["Demo Commerce", "Demo Finance", "Demo Health", "Demo Infrastructure"]
    assert (
        scalar(database, "select o.name from party.setting s join party.party o on o.id = s.default_organization_id")
        == "Demo IT"
    )
    assert scalar(database, "select shared_read from party.party where external_id = 'demo-org-infra'") is True


# --- AC9: the shared flag --------------------------------------------------------------------------------------------


def test_ac9_only_an_organization_can_be_shared_for_reading(database: str) -> None:
    async def scenario(api: Api) -> None:
        sales = await org(api, "Sales")
        ok(await api("POST", "/teams", body={"name": "Ops", "organization_id": sales}, headers=ACTOR), 201)

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('sql', 'test', gen_random_uuid(), null)")
        conn.execute(b"update party.party set shared_read = true where name = 'Sales'")
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(b"update party.party set shared_read = true where name = 'Ops'")
