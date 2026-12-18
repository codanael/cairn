"""Tenancy, step 2 (ADR 0017): write access per organization, with grants and overseers.

A grant gives a person, a team or a machine client a level (`read`, `write`, `overseer`) on an organization and its
subtree. Once an administrator turns the check on, a signed-in writer changes only the CIs of the organizations their
grants cover (administrators: all); a link needs write access to one end and read access to the other (shared
organizations count as read). Sign-in off and trusted callers are not checked.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run

ACTOR = {"X-Actor": "olga", "X-Change-Reason": "grants test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("grants-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"grants_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def machine_token(key: TestKey, client: str, *roles: str) -> str:
    return mint(
        key,
        claims(
            realm_access={"roles": list(roles)},
            preferred_username=f"service-account-{client}",
            sub=f"sub-{client}",
            client_id=client,
            azp=client,
        ),
    )


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, reply.body
    return as_dict(reply.body)


def refused(reply: Answer, message: str | None = None) -> None:
    assert reply.status == 403, reply.body
    if message is not None:
        assert as_dict(reply.body)["detail"] == message


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


@dataclass
class Estate:
    group: str
    retail: str
    shop: str
    health: str
    it: str  # shared for reading
    retail_app: str
    shop_app: str
    health_app: str
    it_server: str
    it_db: str
    team: str


async def _post(api: Api, path: str, body: dict[str, object], code: int = 201) -> dict[str, object]:
    return ok(await api("POST", path, body=body, headers=ACTOR), code)


async def _org(api: Api, name: str, parent: str | None = None) -> str:
    return str((await _post(api, "/organizations", {"name": name, "parent_id": parent}))["id"])


async def _ci(api: Api, name: str, org: str, cls: str = "application") -> str:
    return str((await _post(api, "/cis", {"class": cls, "name": name, "organization_id": org}))["id"])


async def _person(api: Api, name: str, org: str, subject: str | None) -> str:
    body: dict[str, object] = {"name": name, "organization_id": org}
    if subject is not None:
        body["keycloak_subject"] = subject
    return str((await _post(api, "/people", body))["id"])


async def grant(api: Api, org: str, level: str, party: str | None = None, subject: str | None = None) -> str:
    body: dict[str, object] = {"organization_id": org, "level": level}
    body |= {"party_id": party} if party is not None else {"subject": subject}
    return str((await _post(api, "/grants", body))["id"])


def build(url: str, *, checked: bool = True) -> Estate:
    """Group > Retail > Shop, Group > Health, Group > IT (shared). People with grants, set up with sign-in off.

    rita: write on Retail. hugo: write on Health. olga: overseer of Retail and Health. tom: in the team Ops, which has
    write on IT. nobody: a person without grants. The machine client `svc` has write on Group.
    """

    async def scenario(api: Api) -> Estate:
        group = await _org(api, "Group")
        retail = await _org(api, "Retail", group)
        shop = await _org(api, "Shop", retail)
        health = await _org(api, "Health", group)
        it = await _org(api, "IT", group)
        with psycopg.connect(url) as conn:
            conn.execute(b"select cmdb.begin_change('setup')")
            conn.execute(b"update party.party set shared_read = true where id = %s", (it,))
        rita = await _person(api, "Rita", retail, "sub-rita")
        hugo = await _person(api, "Hugo", health, "sub-hugo")
        olga = await _person(api, "Olga", group, "sub-olga")
        tom = await _person(api, "Tom", it, "sub-tom")
        await _person(api, "Nobody", group, "sub-nobody")
        team = str((await _post(api, "/teams", {"name": "Ops", "organization_id": it}))["id"])
        await _post(api, f"/teams/{team}/members", {"person_id": tom})
        await grant(api, retail, "write", party=rita)
        await grant(api, health, "write", party=hugo)
        await grant(api, retail, "overseer", party=olga)
        await grant(api, health, "overseer", party=olga)
        await grant(api, it, "write", party=team)
        await grant(api, group, "write", subject="sub-svc")
        estate = Estate(
            group=group,
            retail=retail,
            shop=shop,
            health=health,
            it=it,
            retail_app=await _ci(api, "app-retail", retail),
            shop_app=await _ci(api, "app-shop", shop),
            health_app=await _ci(api, "app-health", health),
            it_server=await _ci(api, "srv-it", it, "server"),
            it_db=await _ci(api, "db-it", it, "database_instance"),
            team=team,
        )
        if checked:
            ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ACTOR))
        return estate

    return run(Settings(database_url=url), scenario)


# --- AC1: a unit changes only its own items --------------------------------------------------------------------------


def test_ac1_a_unit_cannot_change_move_or_delete_the_items_of_another_unit(database: str, key: TestKey) -> None:
    e = build(database)
    rita = token(key, "rita", "product-owner")

    async def scenario(api: Api) -> None:
        mine = await api("PATCH", f"/cis/{e.retail_app}", token=rita, body={"name": "app-retail-2"})
        assert ok(mine)["name"] == "app-retail-2"
        refused(
            await api("PATCH", f"/cis/{e.health_app}", token=rita, body={"name": "x"}),
            "you have no write access to the organization of this item",
        )
        refused(await api("DELETE", f"/cis/{e.health_app}", token=rita))
        # A move needs write access to the old and the new organization.
        refused(
            await api("PATCH", f"/cis/{e.retail_app}", token=rita, body={"organization_id": e.health}),
            "you have no write access to the organization you chose",
        )
        refused(await api("PATCH", f"/cis/{e.health_app}", token=rita, body={"organization_id": e.retail}))
        refused(
            await api("POST", "/cis", token=rita, body={"class": "application", "name": "x", "organization_id": e.it}),
            "you have no write access to the organization of the new item",
        )
        assert (await api("DELETE", f"/cis/{e.retail_app}", token=rita)).status == 204

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select name from cmdb.ci where id = %s", e.health_app) == "app-health"
    assert scalar(database, "select org_id::text from cmdb.ci where id = %s", e.health_app) == e.health
    assert scalar(database, "select deleted_at is null from cmdb.ci where id = %s", e.health_app) is True


def test_ac1_a_new_item_without_an_organization_gets_the_only_write_grant(database: str, key: TestKey) -> None:
    e = build(database)

    async def scenario(api: Api) -> None:
        made = ok(
            await api(
                "POST",
                "/cis",
                token=token(key, "rita", "product-owner"),
                body={"class": "application", "name": "app-new"},
            ),
            201,
        )
        assert made["organization_id"] == e.retail
        # An overseer of two organizations must choose.
        olga = token(key, "olga", "product-owner")
        several = await api("POST", "/cis", token=olga, body={"class": "application", "name": "app-olga"})
        assert several.status == 422, several.body
        assert "choose the organization" in str(as_dict(several.body)["detail"])
        body = {"class": "application", "name": "app-olga", "organization_id": e.health}
        assert ok(await api("POST", "/cis", token=olga, body=body), 201)["organization_id"] == e.health
        # Without any grant: nothing.
        refused(
            await api(
                "POST", "/cis", token=token(key, "nobody", "product-owner"), body={"class": "application", "name": "x"}
            ),
            "you have no write access to any organization",
        )
        # A token whose subject is no person: nothing either.
        refused(
            await api(
                "PATCH", f"/cis/{e.retail_app}", token=token(key, "stranger", "product-owner"), body={"name": "x"}
            )
        )

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac1_the_rights_per_class_still_apply_inside_the_scope(database: str, key: TestKey) -> None:
    e = build(database)

    async def scenario(api: Api) -> None:
        # An importer: changes servers but may not delete them (product owners no longer write servers, ADR 0066).
        tom = token(key, "tom", "importer")
        refused(
            await api("DELETE", f"/cis/{e.it_server}", token=tom),
            "your roles do not allow deleting items of class Server",
        )
        assert ok(await api("PATCH", f"/cis/{e.it_server}", token=tom, body={"name": "srv-it-2"}))

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC2: overseers, subtrees, teams, machines and administrators ----------------------------------------------------


def test_ac2_an_overseer_of_two_units_changes_both(database: str, key: TestKey) -> None:
    e = build(database)
    olga = token(key, "olga", "product-owner")

    async def scenario(api: Api) -> None:
        assert ok(await api("PATCH", f"/cis/{e.retail_app}", token=olga, body={"name": "r2"}))
        assert ok(await api("PATCH", f"/cis/{e.health_app}", token=olga, body={"name": "h2"}))
        moved = await api("PATCH", f"/cis/{e.retail_app}", token=olga, body={"organization_id": e.health})
        assert ok(moved)["organization_id"] == e.health
        refused(await api("PATCH", f"/cis/{e.it_server}", token=olga, body={"name": "x"}))

        mine = ok(await api("GET", "/me/organizations", token=olga))
        assert mine["checked"] is True and mine["all"] is False and mine["default_organization_id"] is None
        levels = {as_dict(o)["name"]: as_dict(o)["level"] for o in mine["organizations"]}  # type: ignore[attr-defined]
        assert levels["Retail"] == "overseer" and levels["Shop"] == "overseer" and levels["Health"] == "overseer"
        assert levels["IT"] == "read"  # shared
        assert "Group" not in levels

        grants = await api("GET", "/grants", token=olga)
        assert grants.status == 200 and isinstance(grants.body, list)
        overseen = sorted(
            as_dict(as_dict(g)["organization"])["name"]
            for g in grants.body
            if as_dict(g)["level"] == "overseer" and as_dict(as_dict(g)["grantee"])["name"] == "Olga"
        )
        assert overseen == ["Health", "Retail"]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac2_a_grant_covers_the_subtree(database: str, key: TestKey) -> None:
    e = build(database)
    rita = token(key, "rita", "product-owner")

    async def scenario(api: Api) -> None:
        assert ok(await api("PATCH", f"/cis/{e.shop_app}", token=rita, body={"name": "app-shop-2"}))
        moved = await api("PATCH", f"/cis/{e.shop_app}", token=rita, body={"organization_id": e.retail})
        assert ok(moved)["organization_id"] == e.retail
        mine = ok(await api("GET", "/me/organizations", token=rita))
        assert mine["default_organization_id"] == e.retail
        found = {as_dict(o)["name"]: as_dict(o) for o in mine["organizations"]}  # type: ignore[attr-defined]
        assert found["Retail"]["granted"] is True and found["Shop"]["granted"] is False
        assert found["Shop"]["level"] == "write"

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac2_a_team_grant_applies_to_its_members(database: str, key: TestKey) -> None:
    e = build(database)
    tom = token(key, "tom", "operator")  # writes servers (ADR 0066)

    async def scenario(api: Api) -> None:
        assert ok(await api("PATCH", f"/cis/{e.it_server}", token=tom, body={"name": "srv-it-2"}))
        refused(await api("PATCH", f"/cis/{e.retail_app}", token=tom, body={"name": "x"}))

    run(oidc(database), scenario, FakeIssuer([key]))
    # Removed from the team: no access any more.
    tom_id = scalar(database, "select id::text from party.party where keycloak_subject = 'sub-tom'")

    async def removed(api: Api) -> None:
        assert (await api("DELETE", f"/teams/{e.team}/members/{tom_id}", headers=ACTOR)).status == 204

    run(Settings(database_url=database), removed)

    async def after(api: Api) -> None:
        refused(await api("PATCH", f"/cis/{e.it_server}", token=tom, body={"name": "srv-it-3"}))

    run(oidc(database), after, FakeIssuer([key]))


def test_ac2_admins_machines_with_a_grant_and_a_root_grant_write_everywhere(database: str, key: TestKey) -> None:
    e = build(database)

    async def scenario(api: Api) -> None:
        admin = token(key, "ada", "admin")  # no person, no grant: the role is enough
        assert ok(await api("PATCH", f"/cis/{e.health_app}", token=admin, body={"name": "h-admin"}))
        mine = ok(await api("GET", "/me/organizations", token=admin))
        assert mine["all"] is True
        svc = machine_token(key, "svc", "importer")
        assert ok(await api("PATCH", f"/cis/{e.retail_app}", token=svc, body={"name": "r-svc"}))
        assert ok(await api("PATCH", f"/cis/{e.it_server}", token=svc, body={"name": "s-svc"}))
        other = machine_token(key, "other", "importer")
        refused(await api("PATCH", f"/cis/{e.it_server}", token=other, body={"name": "x"}))

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC3: links ------------------------------------------------------------------------------------------------------


def test_ac3_a_link_needs_write_on_one_end_and_read_on_the_other(database: str, key: TestKey) -> None:
    e = build(database)
    rita = token(key, "rita", "product-owner")

    async def scenario(api: Api) -> None:
        body = {"rel_type": "depends_on", "source_id": e.retail_app, "target_id": e.it_db}
        rel = ok(await api("POST", "/relationships", token=rita, body=body), 201)
        body = {"rel_type": "depends_on", "source_id": e.retail_app, "target_id": e.health_app}
        refused(
            await api("POST", "/relationships", token=rita, body=body),
            "linking these items needs write access to the organization of one of them and read access to the other",
        )
        # Hugo reads the IT database (shared) but writes neither end of Rita's link.
        refused(await api("DELETE", f"/relationships/{rel['id']}", token=token(key, "hugo", "product-owner")))
        assert (await api("DELETE", f"/relationships/{rel['id']}", token=rita)).status == 204

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from cmdb.ci_rel where deleted_at is null") == 0


# --- AC4: CSV import -------------------------------------------------------------------------------------------------


def test_ac4_csv_rows_outside_the_write_scope_are_row_errors(database: str, key: TestKey) -> None:
    build(database)
    rita = token(key, "rita", "product-owner")
    olga = token(key, "olga", "product-owner")
    csv = (
        "class,name,lifecycle,organization\n"
        "application,app-retail,active,\n"  # update in Retail: fine
        "application,app-new,,\n"  # new, no organization: Retail, the only grant
        "application,app-health,active,\n"  # update in Health: no
        "application,app-x,,Health\n"  # new in Health: no
        "application,app-shop,,Health\n"  # move from Shop to Health: no
    )
    rel_csv = (
        "source_class,source_name,rel_type,target_class,target_name\n"
        "application,app-retail,depends_on,database_instance,db-it\n"
        "application,app-retail,depends_on,application,app-health\n"
    )

    async def scenario(api: Api) -> None:
        check = ok(await api("POST", "/imports/cis", token=rita, body=csv))
        rows = {as_dict(r)["line"]: as_dict(r) for r in check["rows"]}  # type: ignore[attr-defined]
        assert rows[2]["action"] == "update" and rows[3]["action"] == "create" and rows[3]["messages"] == []
        assert rows[4]["messages"] == ["you have no write access to the organization of this item"]
        assert rows[5]["messages"] == ['you have no write access to organization "Health"']
        assert rows[6]["messages"] == ['you have no write access to organization "Health"']
        assert check["errors"] == 3
        apply = await api("POST", "/imports/cis?apply=true", token=rita, body=csv)
        assert apply.status == 422 and as_dict(apply.body)["applied"] is False

        good = ok(await api("POST", "/imports/cis?apply=true", token=rita, body="class,name\napplication,app-new\n"))
        assert good["applied"] is True and good["created"] == 1

        several = ok(await api("POST", "/imports/cis", token=olga, body="class,name\napplication,app-o\n"))
        messages = as_dict(several["rows"][0])["messages"]  # type: ignore[index]
        assert messages == [
            "you have write access to several organizations: choose the organization of the new item "
            "(column organization)"
        ]

        rels = ok(await api("POST", "/imports/relationships", token=rita, body=rel_csv))
        by_line = {as_dict(r)["line"]: as_dict(r) for r in rels["rows"]}  # type: ignore[attr-defined]
        assert by_line[2]["action"] == "create"
        assert by_line[3]["action"] == "error"
        assert "needs write access to the organization of one of them" in str(by_line[3]["messages"])

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select org_id::text from cmdb.ci where name = 'app-new'") == build_retail(database)


def build_retail(url: str) -> str:
    return str(scalar(url, "select id::text from party.party where kind = 'organization' and name = 'Retail'"))


# --- AC5: grants are data, kept with their history, changed by administrators ---------------------------------------


def test_ac5_only_an_admin_changes_grants_and_each_change_is_kept(database: str, key: TestKey) -> None:
    e = build(database, checked=False)
    admin = token(key, "ada", "admin")
    hugo = token(key, "hugo", "product-owner")
    importer = token(key, "ivan", "importer")
    headers = {"X-Change-Reason": "unit Health joins Retail"}

    async def scenario(api: Api) -> None:
        hugo_id = str(scalar(database, "select id::text from party.party where keycloak_subject = 'sub-hugo'"))
        body = {"party_id": hugo_id, "organization_id": e.retail, "level": "read"}
        refused(
            await api("POST", "/grants", token=hugo, body=body),
            "only an administrator can change access by organization",
        )
        refused(await api("POST", "/grants", token=importer, body=body))
        made = ok(await api("POST", "/grants", token=admin, body=body, headers=headers), 201)
        assert as_dict(made["grantee"]) == {"kind": "person", "id": hugo_id, "name": "Hugo", "active": True}
        assert as_dict(made["organization"])["name"] == "Retail"
        assert (await api("POST", "/grants", token=admin, body=body)).status == 409
        changed = await api("PATCH", f"/grants/{made['id']}", token=admin, body={"level": "write", "row_version": 1})
        assert ok(changed)["level"] == "write" and ok(changed)["row_version"] == 2
        stale = await api("PATCH", f"/grants/{made['id']}", token=admin, body={"level": "read", "row_version": 1})
        assert stale.status == 409
        refused(await api("DELETE", f"/grants/{made['id']}", token=hugo))
        assert (await api("DELETE", f"/grants/{made['id']}", token=admin)).status == 204
        assert (await api("DELETE", f"/grants/{made['id']}", token=admin)).status == 404

        refused(await api("PUT", "/write-scope", token=hugo, body={"checked": True}))
        assert ok(await api("PUT", "/write-scope", token=admin, body={"checked": True}))["checked"] is True
        assert ok(await api("GET", "/write-scope", token=hugo))["checked"] is True

        history = await api("GET", "/grants/history?limit=4", token=hugo)
        assert history.status == 200 and isinstance(history.body, list) and len(history.body) == 4
        latest = [as_dict(h) for h in history.body]
        assert latest[0]["kind"] == "switch" and latest[0]["checked"] is True and latest[0]["actor"] == "ada"
        assert [(h["old_level"], h["new_level"]) for h in latest[1:]] == [
            ("write", None),
            ("read", "write"),
            (None, "read"),
        ]
        assert latest[3]["reason"] == "unit Health joins Retail"
        assert as_dict(latest[3]["grantee"])["name"] == "Hugo"
        assert as_dict(latest[3]["organization"])["name"] == "Retail"

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac5_grants_go_to_active_people_and_teams_on_active_organizations(database: str) -> None:
    e = build(database, checked=False)

    async def scenario(api: Api) -> None:
        def body(**fields: object) -> dict[str, object]:
            return {"organization_id": e.retail, "level": "write", **fields}

        for wrong, message in (
            (body(party_id=e.health), "access is given to a person or a team, not to an organization"),
            (body(party_id="00000000-0000-4000-8000-000000000000"), "unknown person or team"),
            (body(organization_id=e.team, party_id=e.team), "unknown organization"),
        ):
            reply = await api("POST", "/grants", body=wrong, headers=ACTOR)
            assert reply.status == 422 and as_dict(reply.body)["detail"] == message, reply.body
        both = await api("POST", "/grants", body=body(party_id=e.team, subject="x"), headers=ACTOR)
        assert both.status == 422
        team = ok(await api("POST", "/grants", body=body(party_id=e.team), headers=ACTOR), 201)
        assert as_dict(team["grantee"])["kind"] == "team"
        machine = ok(await api("POST", "/grants", body=body(subject="sub-robot"), headers=ACTOR), 201)
        assert as_dict(machine["grantee"]) == {"kind": "machine", "id": None, "name": "sub-robot", "active": True}
        listed = await api("GET", f"/grants?organization_id={e.retail}")
        assert isinstance(listed.body, list) and len(listed.body) >= 4

    run(Settings(database_url=database), scenario)
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as caught:
        conn.execute(b"select cmdb.begin_change('sql')")
        conn.execute(b"update rights.org_grant set org_id = %s", (e.health,))
    assert caught.value.sqlstate == "CMD01"


# --- AC6: what stays as before ---------------------------------------------------------------------------------------


def test_ac6_open_mode_and_the_switch_off_check_nothing(database: str, key: TestKey) -> None:
    e = build(database)

    async def open_mode(api: Api) -> None:
        assert ok(await api("PATCH", f"/cis/{e.health_app}", body={"name": "h-open"}, headers=ACTOR))
        made = ok(await api("POST", "/cis", body={"class": "application", "name": "app-open"}, headers=ACTOR), 201)
        assert made["organization_name"] == "IT department"  # the default organization, as before
        mine = ok(await api("GET", "/me/organizations"))
        assert mine["all"] is True

    run(Settings(database_url=database), open_mode)
    with psycopg.connect(database) as conn:  # a trusted caller in SQL
        conn.execute(b"select cmdb.begin_change('sql')")
        conn.execute(b"update cmdb.ci set name = 'h-sql' where id = %s", (e.health_app,))
        conn.execute(b"select rights.set_write_scope_checked(false)")

    async def switched_off(api: Api) -> None:
        nobody = token(key, "nobody", "product-owner")
        assert ok(await api("PATCH", f"/cis/{e.health_app}", token=nobody, body={"name": "h-off"}))
        made = ok(await api("POST", "/cis", token=nobody, body={"class": "application", "name": "app-off"}), 201)
        assert made["organization_name"] == "IT department"
        mine = ok(await api("GET", "/me/organizations", token=nobody))
        assert mine["checked"] is False and mine["all"] is True

    run(oidc(database), switched_off, FakeIssuer([key]))


def test_ac6_roles_without_a_resolved_scope_are_refused_when_checked(database: str) -> None:
    e = build(database)
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as caught:
        conn.execute(b"select cmdb.begin_change('sql')")
        conn.execute(b"select rights.set_roles(array['admin'])")  # roles, but no scope: fail closed
        conn.execute(b"update cmdb.ci set name = 'x' where id = %s", (e.health_app,))
    assert caught.value.sqlstate == "CMD03"


# --- AC7: the data the scope comes from is guarded -------------------------------------------------------------------


def _party_id(url: str, subject: str) -> str:
    return str(scalar(url, "select id::text from party.party where keycloak_subject = %s", subject))


def test_ac7_an_importer_cannot_widen_their_scope_through_people_and_teams(database: str, key: TestKey) -> None:
    e = build(database)

    async def setup(api: Api) -> str:
        ivan = await _person(api, "Ivan", e.shop, "sub-ivan")
        await grant(api, e.shop, "write", party=ivan)  # a narrow grant
        return ivan

    ivan = run(Settings(database_url=database), setup)
    olga = _party_id(database, "sub-olga")
    importer = token(key, "ivan", "importer")
    team_reason = "only an administrator can change the members of a team with access grants"
    subject_reason = (
        "only an administrator can change the sign-in subject of a person while access by organization is checked"
    )

    async def scenario(api: Api) -> None:
        refused(await api("POST", f"/teams/{e.team}/members", token=importer, body={"person_id": ivan}), team_reason)
        tom = _party_id(database, "sub-tom")
        refused(await api("DELETE", f"/teams/{e.team}/members/{tom}", token=importer), team_reason)
        # Taking the subject of a person with grants, or giving a subject at all.
        refused(
            await api("PATCH", f"/people/{olga}", token=importer, body={"keycloak_subject": "sub-x"}), subject_reason
        )
        refused(await api("PATCH", f"/people/{ivan}", token=importer, body={"keycloak_subject": "sub-olga"}))
        refused(await api("PATCH", f"/people/{olga}", token=importer, body={"keycloak_subject": None}))
        body = {"name": "Mallory", "organization_id": e.shop, "keycloak_subject": "sub-mallory"}
        refused(await api("POST", "/people", token=importer, body=body), subject_reason)
        # Other changes of people and teams stay open to the importer.
        assert ok(await api("PATCH", f"/people/{olga}", token=importer, body={"name": "Olga B."}))["name"] == "Olga B."
        free = ok(await api("POST", "/teams", token=importer, body={"name": "Free", "organization_id": e.shop}), 201)
        assert (
            await api("POST", f"/teams/{free['id']}/members", token=importer, body={"person_id": ivan})
        ).status == 201
        # An administrator may.
        admin = token(key, "ada", "admin")
        assert (await api("POST", f"/teams/{e.team}/members", token=admin, body={"person_id": ivan})).status == 201

    run(oidc(database), scenario, FakeIssuer([key]))
    assert _party_id(database, "sub-olga") == olga


def test_ac7_with_the_check_off_the_importer_still_maps_people(database: str, key: TestKey) -> None:
    e = build(database, checked=False)
    importer = token(key, "ivan", "importer")

    async def scenario(api: Api) -> None:
        body = {"name": "Mallory", "organization_id": e.shop, "keycloak_subject": "sub-mallory"}
        mallory = ok(await api("POST", "/people", token=importer, body=body), 201)
        reply = await api("POST", f"/teams/{e.team}/members", token=importer, body={"person_id": mallory["id"]})
        assert reply.status == 201, reply.body

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac7_a_party_or_organization_with_grants_cannot_be_deleted(database: str) -> None:
    e = build(database)

    async def setup(api: Api) -> tuple[str, str]:
        empty = await _org(api, "Empty", e.group)
        return empty, await grant(api, empty, "read", party=e.team)

    empty, empty_grant = run(Settings(database_url=database), setup)
    rita = _party_id(database, "sub-rita")
    for target in (rita, empty, e.team):
        with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as caught:
            conn.execute(b"select cmdb.begin_change('sql')")
            conn.execute(b"delete from party.party where id = %s", (target,))
        assert caught.value.sqlstate == "CMD01"
        assert caught.value.diag.message_primary == (
            "this organization, team or person has access grants: remove them first"
        )
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('sql')")
        conn.execute(b"delete from rights.org_grant where id = %s", (empty_grant,))
        conn.execute(b"delete from party.party where id = %s", (empty,))
    assert scalar(database, "select count(*) from party.party where id = %s", empty) == 0


def test_ac7_a_deactivated_person_or_team_loses_its_scope(database: str, key: TestKey) -> None:
    e = build(database)
    rita = _party_id(database, "sub-rita")

    async def deactivate(api: Api) -> None:
        assert (await api("DELETE", f"/people/{rita}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/teams/{e.team}", headers=ACTOR)).status == 204

    run(Settings(database_url=database), deactivate)

    async def scenario(api: Api) -> None:
        refused(
            await api("PATCH", f"/cis/{e.retail_app}", token=token(key, "rita", "product-owner"), body={"name": "x"})
        )
        refused(await api("PATCH", f"/cis/{e.it_server}", token=token(key, "tom", "product-owner"), body={"name": "x"}))
        mine = ok(await api("GET", "/me/organizations", token=token(key, "rita", "product-owner")))
        assert mine["default_organization_id"] is None

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC8: the only write grant ignores grants under another one ------------------------------------------------------


def test_ac8_a_grant_under_another_grant_does_not_count_as_a_second_organization(database: str, key: TestKey) -> None:
    e = build(database)
    rita_id = _party_id(database, "sub-rita")

    async def setup(api: Api) -> None:
        await grant(api, e.shop, "overseer", party=rita_id)  # Shop is under Retail, where Rita writes already

    run(Settings(database_url=database), setup)
    rita = token(key, "rita", "product-owner")

    async def scenario(api: Api) -> None:
        made = ok(await api("POST", "/cis", token=rita, body={"class": "application", "name": "app-one"}), 201)
        assert made["organization_id"] == e.retail
        assert ok(await api("GET", "/me/organizations", token=rita))["default_organization_id"] == e.retail
        check = ok(await api("POST", "/imports/cis", token=rita, body="class,name\napplication,app-two\n"))
        assert check["errors"] == 0

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC9: restore and relationship import outside the scope ----------------------------------------------------------


def test_ac9_restoring_a_deleted_item_outside_the_scope_is_refused(database: str) -> None:
    e = build(database)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('sql')")
        conn.execute(
            b"update cmdb.ci set deleted_at = now() where id = any(%s::uuid[])", ([e.health_app, e.retail_app],)
        )
    caller = b"select cmdb.begin_change('rita', 'restore', null, null, 'api', 'sub-rita', array['product-owner'])"
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as caught:
        conn.execute(caller)
        conn.execute(b"update cmdb.ci set deleted_at = null where id = %s", (e.health_app,))
    assert caught.value.sqlstate == "CMD03"
    assert caught.value.diag.message_primary == "you have no write access to the organization of this item"
    with psycopg.connect(database) as conn:
        conn.execute(caller)
        conn.execute(b"update cmdb.ci set deleted_at = null where id = %s", (e.retail_app,))
    assert scalar(database, "select deleted_at is null from cmdb.ci where id = %s", e.health_app) is False
    assert scalar(database, "select deleted_at is null from cmdb.ci where id = %s", e.retail_app) is True


def test_ac9_applying_a_relationship_import_outside_the_scope_gives_row_errors(database: str, key: TestKey) -> None:
    build(database)
    rel_csv = (
        "source_class,source_name,rel_type,target_class,target_name\n"
        "application,app-retail,depends_on,database_instance,db-it\n"
        "application,app-retail,depends_on,application,app-health\n"
    )

    async def scenario(api: Api) -> None:
        reply = await api(
            "POST", "/imports/relationships?apply=true", token=token(key, "rita", "product-owner"), body=rel_csv
        )
        assert reply.status == 422, reply.body
        result = as_dict(reply.body)
        assert result["applied"] is False and result["errors"] == 1
        by_line = {as_dict(r)["line"]: as_dict(r) for r in result["rows"]}  # type: ignore[attr-defined]
        assert by_line[3]["action"] == "error"
        assert "needs write access to the organization of one of them" in str(by_line[3]["messages"])

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from cmdb.ci_rel") == 0
