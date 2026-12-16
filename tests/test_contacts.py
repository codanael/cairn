"""Contacts with a role on a CI, and business criticality (roadmap 2.3, ADR 0015 and ADR 0018, migration 0017).

A person or a team has a role on a CI (`party.ci_contact`): the roles are data, every change is a version with its
change set, a removed contact stays in the history. Changing the contacts of a CI needs the right to change the CI
(class right `update` and write access to its organization). With read isolation, a contact is visible when its CI and
its person or team are. Business criticality is a column of the CI; its effective criticality is the highest among the
CI and the CIs its failure impacts that the caller may read.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import threading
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
from cairn.cmdb import store
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import Estate, build

ACTOR = {"X-Actor": "olga", "X-Change-Reason": "who runs it", "X-Change-Ticket": "CHG-7", "X-Cairn-Origin": "ui"}
CANARY_WORDS = ("zeta", "omega")


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("contacts-key-1")


def _new_database(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "contacts")


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, reply.body
    return as_dict(reply.body)


def items(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, reply.body
    body = reply.body
    if isinstance(body, dict):
        body = body["items"]
    assert isinstance(body, list), body
    return [as_dict(x) for x in body]


def refused(reply: Answer, code: int, words: str) -> None:
    assert reply.status == code, (reply.status, reply.body)
    assert words in str(as_dict(reply.body)["detail"]), reply.body


def sql(url: str, statement: str, *params: object) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('test', 'contacts test')")
        conn.execute(statement.encode(), params)


async def _post(api: Api, path: str, body: dict[str, object], headers: dict[str, str] = ACTOR) -> dict[str, object]:
    return ok(await api("POST", path, body=body, headers=headers), 201)


async def _id(api: Api, path: str, body: dict[str, object]) -> str:
    return str((await _post(api, path, body))["id"])


async def _ci(api: Api, name: str, cls: str, **fields: object) -> str:
    return await _id(api, "/cis", {"class": cls, "name": name, "lifecycle": "active", **fields})


async def _rel(api: Api, rel_type: str, source: str, target: str) -> None:
    await _post(api, "/relationships", {"rel_type": rel_type, "source_id": source, "target_id": target})


async def _contact(api: Api, ci: str, party: str, role: str, headers: dict[str, str] = ACTOR) -> Answer:
    return await api("POST", f"/cis/{ci}/contacts", body={"party_id": party, "role": role}, headers=headers)


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


# --- Roles, contacts and their history -------------------------------------------------------------------------------


def test_contacts_have_a_role_from_the_list_and_every_change_is_in_the_history(database: str) -> None:
    async def scenario(api: Api) -> None:
        roles = items(await api("GET", "/contact-roles"))
        codes = [r["code"] for r in roles]
        assert {"owner", "technical_owner", "business_owner", "support_team", "security_contact"} <= set(codes)
        assert codes.index("owner") < codes.index("support_team")
        assert all(r["active"] is True and r["label"] for r in roles)

        org = await _id(api, "/organizations", {"name": "Retail"})
        pat = await _id(api, "/people", {"name": "Pat Sample", "organization_id": org})
        ops = await _id(api, "/teams", {"name": "App Ops", "organization_id": org})
        app = await _ci(api, "shop", "application")

        added = ok(await _contact(api, app, pat, "owner"), 201)
        assert added["role"] == "owner" and added["role_label"] == "Owner" and added["ci_id"] == app
        assert as_dict(added["party"]) == {"id": pat, "kind": "person", "name": "Pat Sample", "active": True}
        team = ok(await _contact(api, app, ops, "support_team"), 201)
        assert as_dict(team["party"])["kind"] == "team"

        listed = items(await api("GET", f"/cis/{app}/contacts"))
        assert [(c["role"], as_dict(c["party"])["name"]) for c in listed] == [
            ("owner", "Pat Sample"),
            ("support_team", "App Ops"),
        ]

        # The same role twice is a duplicate; a person may have several roles.
        refused(await _contact(api, app, pat, "owner"), 409, "already exists")
        ok(await _contact(api, app, pat, "security_contact"), 201)
        # Bad references.
        refused(await _contact(api, app, pat, "chief"), 422, "unknown contact role")
        refused(await _contact(api, app, org, "owner"), 422, "person or a team, not an organization")
        refused(await _contact(api, app, "00000000-0000-4000-8000-000000000000", "owner"), 422, "unknown person")
        assert (await _contact(api, "00000000-0000-4000-8000-000000000000", pat, "owner")).status == 404
        gone = await _id(api, "/people", {"name": "Gone Person"})
        ok(await api("PATCH", f"/people/{gone}", body={"active": False}, headers=ACTOR))
        refused(await _contact(api, app, gone, "owner"), 422, "inactive")

        # A role no longer used stays on its contacts but cannot be given.
        sql(database, "update party.contact_role set active = false where code = 'security_contact'")
        refused(await _contact(api, app, ops, "security_contact"), 422, "no longer used")
        sql(database, "insert into party.contact_role (code, label, sort_order) values ('dpo', 'Data protection', 60)")
        assert "dpo" in [r["code"] for r in items(await api("GET", "/contact-roles"))]

        # Change the role, with row_version; then remove.
        contact = str(team["id"])
        stale = await api(
            "PATCH", f"/cis/{app}/contacts/{contact}", body={"role": "technical_owner", "row_version": 9}, headers=ACTOR
        )
        assert stale.status == 409, stale.body
        changed = ok(
            await api(
                "PATCH",
                f"/cis/{app}/contacts/{contact}",
                body={"role": "technical_owner", "row_version": 1},
                headers=ACTOR,
            )
        )
        assert changed["role"] == "technical_owner" and changed["row_version"] == 2
        assert (await api("DELETE", f"/cis/{app}/contacts/{contact}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/cis/{app}/contacts/{contact}", headers=ACTOR)).status == 404
        assert ops not in [as_dict(c["party"])["id"] for c in items(await api("GET", f"/cis/{app}/contacts"))]
        # Removed: it can be given again, as a new contact.
        ok(await _contact(api, app, ops, "support_team"), 201)

        versions = items(await api("GET", f"/cis/{app}/contacts/history"))
        mine = [v for v in versions if v["contact_id"] == contact]
        assert [v["op"] for v in mine] == ["I", "U", "D"]
        assert as_dict(mine[0]["diff"])["role"] == [None, "support_team"]
        assert as_dict(mine[1]["diff"]) == {"role": ["support_team", "technical_owner"]}
        assert "deleted_at" in as_dict(mine[2]["diff"])
        assert as_dict(mine[0]["refs"]) == {ops: "App Ops"}
        cs = as_dict(mine[0]["change_set"])
        assert cs["actor"] == "olga" and cs["reason"] == "who runs it" and cs["ticket_ref"] == "CHG-7"
        assert cs["origin"] == "ui"

        # The history of a person stays about the person and their memberships.
        person_versions = items(await api("GET", f"/parties/{pat}/history"))
        assert {v["entity"] for v in person_versions} == {"party"}

        # A deleted CI keeps its contacts as they were.
        assert (await api("DELETE", f"/cis/{app}", headers=ACTOR)).status == 204
        assert len(items(await api("GET", f"/cis/{app}/contacts"))) == 3
        refused(await _contact(api, app, ops, "owner"), 422, "deleted")

    run(open_mode(database), scenario)


def test_a_contact_never_moves_and_writes_need_a_change_set(database: str) -> None:
    async def scenario(api: Api) -> tuple[str, str]:
        pat = await _id(api, "/people", {"name": "Pat Sample"})
        app = await _ci(api, "shop", "application")
        return str(ok(await _contact(api, app, pat, "owner"), 201)["id"]), pat

    contact, pat = run(open_mode(database), scenario)
    other = run(open_mode(database), lambda api: _id(api, "/people", {"name": "Other"}))
    with pytest.raises(psycopg.Error, match="cannot move"):
        sql(database, "update party.ci_contact set party_id = %s where id = %s", other, contact)
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error, match="no change set"):
        conn.execute(b"update party.ci_contact set role = 'support_team' where id = %s", (contact,))
    sql(database, "update party.ci_contact set deleted_at = now() where id = %s", contact)
    with pytest.raises(psycopg.Error, match="was removed"):
        sql(database, "update party.ci_contact set deleted_at = null where id = %s", contact)
    assert pat


# --- What a person or a team owns ------------------------------------------------------------------------------------


def test_a_person_and_a_team_see_the_items_they_have_a_role_on(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await _id(api, "/organizations", {"name": "Retail"})
        pat = await _id(api, "/people", {"name": "Pat Sample", "organization_id": org})
        ops = await _id(api, "/teams", {"name": "App Ops", "organization_id": org})
        await _post(api, f"/teams/{ops}/members", {"person_id": pat})
        shop = await _ci(api, "shop", "application", criticality="high")
        cart = await _ci(api, "cart", "application")
        old = await _ci(api, "old-app", "application")
        await _contact(api, shop, pat, "owner")
        await _contact(api, old, pat, "owner")
        await _contact(api, cart, ops, "support_team")
        await _contact(api, shop, pat, "security_contact")
        assert (await api("DELETE", f"/cis/{old}", headers=ACTOR)).status == 204

        own = items(await api("GET", f"/people/{pat}/contacts"))
        assert [(as_dict(c["ci"])["name"], c["role"]) for c in own] == [("shop", "owner"), ("shop", "security_contact")]
        first = as_dict(own[0]["ci"])
        assert first["class"] == "application" and first["class_label"] == "Application"
        assert first["criticality"] == "high" and first["organization_name"] and own[0]["via_team"] is None

        owners = items(await api("GET", f"/people/{pat}/contacts?role=owner"))
        assert [as_dict(c["ci"])["name"] for c in owners] == ["shop"]

        with_teams = items(await api("GET", f"/people/{pat}/contacts" + "?include_teams=true"))
        via = [c for c in with_teams if as_dict(c["ci"])["name"] == "cart"]
        assert len(via) == 1 and as_dict(via[0]["via_team"])["name"] == "App Ops"

        team = items(await api("GET", f"/teams/{ops}/contacts"))
        assert [(as_dict(c["ci"])["name"], c["role"]) for c in team] == [("cart", "support_team")]
        assert (await api("GET", f"/people/{ops}/contacts")).status == 404  # a team is not a person
        assert (await api("GET", "/teams/00000000-0000-4000-8000-000000000000/contacts")).status == 404

    run(open_mode(database), scenario)


# --- Rights and write scope ------------------------------------------------------------------------------------------


def test_changing_contacts_needs_the_right_to_change_the_item_and_write_access_to_its_organization(
    database: str, key: TestKey
) -> None:
    e = build(database)

    async def setup(api: Api) -> str:
        # The importer may write unit A: only the class right is missing (below).
        await _post(api, "/grants", {"organization_id": e.retail, "level": "write", "subject": "sub-ivan"})
        return await _id(api, "/teams", {"name": "IT Support", "organization_id": e.it})

    it_team = run(open_mode(database), setup)
    alma = token(key, "alma", "product-owner", "operator")  # the class right on the server it_esx (ADR 0066)
    rita = token(key, "rita", "rssi")
    ivan = token(key, "ivan", "importer")

    async def scenario(api: Api) -> None:
        # In unit A, with a team of the shared IT organization: allowed.
        added = await api(
            "POST", f"/cis/{e.alpha_app}/contacts", body={"party_id": it_team, "role": "support_team"}, token=alma
        )
        assert added.status == 201, added.body
        contact = str(as_dict(added.body)["id"])
        assert (await api("DELETE", f"/cis/{e.alpha_app}/contacts/{contact}", token=alma)).status == 204
        # A shared item the unit may only read: no write access.
        refused(
            await api("POST", f"/cis/{e.it_esx}/contacts", body={"party_id": e.alma, "role": "owner"}, token=alma),
            403,
            "no write access",
        )
        # A read-only role is refused by the API.
        reply = await api(
            "POST", f"/cis/{e.alpha_app}/contacts", body={"party_id": e.alma, "role": "owner"}, token=rita
        )
        assert reply.status == 403, reply.body
        # A role without the class right `update`.
        refused(
            await api("POST", f"/cis/{e.alpha_app}/contacts", body={"party_id": e.alma, "role": "owner"}, token=ivan),
            403,
            "roles do not allow changing",
        )

    sql(database, "update rights.class_right set allowed = false where role = 'importer' and action = 'update'")
    run(oidc(database), scenario, FakeIssuer([key]))


# --- Read isolation --------------------------------------------------------------------------------------------------


def _assert_no_leak(e: Estate, what: str, reply: Answer) -> None:
    assert reply.status < 500, (what, reply.status, reply.body)
    text = json.dumps(reply.body).lower()
    for canary in (*CANARY_WORDS, e.zelda, e.zeta_app, e.zeta_inst, e.zeta_team, e.health, e.group):
        assert canary.lower() not in text, f"{what} leaks {canary!r}: {reply.body}"


def test_contacts_are_visible_only_when_the_item_and_the_person_or_team_are(database: str, key: TestKey) -> None:
    e = build(database)

    async def setup(api: Api) -> str:
        it_team = await _id(api, "/teams", {"name": "IT Support", "organization_id": e.it})
        for ci, party, role in (
            (e.alpha_app, e.alma, "owner"),
            (e.alpha_app, it_team, "support_team"),
            (e.alpha_app, e.zelda, "business_owner"),  # a person of unit B on an item of unit A
            (e.zeta_app, e.zelda, "owner"),
            (e.zeta_app, e.alpha_team, "support_team"),  # a team of unit A on an item of unit B
            (e.zeta_app, it_team, "support_team"),
            (e.zeta_app, e.alma, "security_contact"),  # a person of unit A on an item of unit B
        ):
            ok(await _contact(api, ci, party, role), 201)
        return it_team

    it_team = run(open_mode(database), setup)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        shown = items(await api("GET", f"/cis/{e.alpha_app}/contacts", token=alma))
        assert {(as_dict(c["party"])["id"], c["role"]) for c in shown} == {
            (e.alma, "owner"),
            (it_team, "support_team"),
        }
        assert (await api("GET", f"/cis/{e.zeta_app}/contacts", token=alma)).status == 404
        assert (await api("GET", f"/cis/{e.zeta_app}/contacts/history", token=alma)).status == 404
        versions = items(await api("GET", f"/cis/{e.alpha_app}/contacts/history", token=alma))
        assert len(versions) == 2
        mine = items(await api("GET", f"/people/{e.alma}/contacts" + "?include_teams=true", token=alma))
        assert [as_dict(c["ci"])["id"] for c in mine] == [e.alpha_app]
        assert items(await api("GET", f"/teams/{e.alpha_team}/contacts", token=alma)) == []
        assert [as_dict(c["ci"])["id"] for c in items(await api("GET", f"/teams/{it_team}/contacts", token=alma))] == [
            e.alpha_app
        ]
        assert (await api("GET", f"/people/{e.zelda}/contacts", token=alma)).status == 404
        for path in (
            f"/cis/{e.alpha_app}/contacts",
            f"/cis/{e.alpha_app}/contacts/history",
            f"/people/{e.alma}/contacts?include_teams=true",
            f"/teams/{e.alpha_team}/contacts",
            f"/teams/{it_team}/contacts",
            f"/people/{e.zelda}/contacts",
            f"/cis/{e.zeta_app}/contacts",
        ):
            _assert_no_leak(e, path, await api("GET", path, token=alma))

        # A person the caller cannot see is unknown, as one that does not exist.
        refused(
            await api("POST", f"/cis/{e.alpha_app}/contacts", body={"party_id": e.zelda, "role": "owner"}, token=alma),
            422,
            "unknown person or team",
        )
        # An item the caller cannot see answers 404.
        reply = await api("POST", f"/cis/{e.zeta_app}/contacts", body={"party_id": e.alma, "role": "owner"}, token=alma)
        assert reply.status == 404, reply.body
        # Alma still writes the contacts of her unit, with a team of the shared organization.
        ok(
            await api(
                "POST",
                f"/cis/{e.alpha_app}/contacts",
                body={"party_id": it_team, "role": "technical_owner"},
                token=alma,
            ),
            201,
        )

    run(oidc(database), scenario, FakeIssuer([key]))

    # Fail closed: the role cairn_scoped without a scope sees no contact.
    with psycopg.connect(database) as conn:
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from party.ci_contact").fetchone() == (0,)
        assert conn.execute(b"select count(*) from party.contact_role").fetchone() != (0,)


# --- Business criticality --------------------------------------------------------------------------------------------


def test_criticality_is_read_written_filtered_and_kept_in_history(database: str) -> None:
    async def scenario(api: Api) -> None:
        svc = ok(
            await api(
                "POST",
                "/cis",
                body={"class": "business_service", "name": "pay", "criticality": "critical"},
                headers=ACTOR,
            ),
            201,
        )
        assert svc["criticality"] == "critical"
        plain = await _ci(api, "plain", "application")
        assert ok(await api("GET", f"/cis/{plain}"))["criticality"] is None
        bad = await api(
            "POST", "/cis", body={"class": "application", "name": "x", "criticality": "urgent"}, headers=ACTOR
        )
        assert bad.status == 422

        changed = ok(await api("PATCH", f"/cis/{plain}", body={"criticality": "medium"}, headers=ACTOR))
        assert changed["criticality"] == "medium"
        kept = ok(await api("PATCH", f"/cis/{plain}", body={"name": "plain-2"}, headers=ACTOR))
        assert kept["criticality"] == "medium"

        page = ok(await api("GET", "/cis" + "?criticality=critical&criticality=medium"))
        assert {as_dict(i)["name"]: as_dict(i)["criticality"] for i in items_of(page)} == {
            "pay": "critical",
            "plain-2": "medium",
        }
        only = ok(await api("GET", "/cis" + "?criticality=critical"))
        assert [as_dict(i)["name"] for i in items_of(only)] == ["pay"]
        assert (await api("GET", "/cis" + "?criticality=urgent")).status == 422

        cleared = ok(await api("PATCH", f"/cis/{plain}", body={"criticality": None}, headers=ACTOR))
        assert cleared["criticality"] is None
        versions = items(await api("GET", f"/cis/{plain}/history"))
        diffs = [as_dict(v["diff"]) for v in versions]
        assert {"criticality": [None, "medium"]} in diffs and {"criticality": ["medium", None]} in diffs

    run(open_mode(database), scenario)


def items_of(page: dict[str, object]) -> list[object]:
    found = page["items"]
    assert isinstance(found, list)
    return found


def test_effective_criticality_is_the_highest_of_what_a_failure_impacts(database: str) -> None:
    async def scenario(api: Api) -> None:
        server = await _ci(api, "srv", "server")
        vm = await _ci(api, "vm", "virtual_machine")
        inst = await _ci(api, "app-prod", "application_instance", attrs={"ha_mode": "none"})
        app = await _ci(api, "app", "application", criticality="low")
        svc = await _ci(api, "svc", "business_service", criticality="critical")
        planned = await _ci(api, "svc-planned", "business_service", criticality="critical")
        lone = await _ci(api, "lone", "server")
        own = await _ci(api, "own", "application", criticality="high")
        svc2 = await _ci(api, "svc-2", "business_service", criticality="medium")
        await _rel(api, "runs_on", vm, server)
        await _rel(api, "runs_on", inst, vm)
        await _rel(api, "contains", app, inst)
        await _rel(api, "depends_on", svc, app)
        await _rel(api, "depends_on", svc2, own)
        ok(await api("PATCH", f"/cis/{planned}", body={"lifecycle": "planned"}, headers=ACTOR))
        await _rel(api, "depends_on", planned, own)

        for ci in (server, vm, inst, app):
            got = ok(await api("GET", f"/cis/{ci}/criticality"))
            assert got["effective_criticality"] == "critical", got
            assert as_dict(got["source"]) == {"id": svc, "name": "svc", "class": "business_service"}
        assert ok(await api("GET", f"/cis/{app}/criticality"))["criticality"] == "low"
        top = ok(await api("GET", f"/cis/{svc}/criticality"))
        assert top["effective_criticality"] == "critical" and top["source"] is None
        # Its own value wins over a lower one; a planned service carries no impact.
        mine = ok(await api("GET", f"/cis/{own}/criticality"))
        assert mine == {
            "ci_id": own,
            "criticality": "high",
            "effective_criticality": "high",
            "source": None,
            "hidden_impacted": 0,
        }
        nothing = ok(await api("GET", f"/cis/{lone}/criticality"))
        assert nothing["criticality"] is None and nothing["effective_criticality"] is None
        assert (await api("GET", "/cis/00000000-0000-4000-8000-000000000000/criticality")).status == 404

    run(open_mode(database), scenario)


def test_effective_criticality_walks_the_full_graph_but_counts_only_what_the_caller_reads(
    database: str, key: TestKey
) -> None:
    e = build(database)
    sql(database, "update cmdb.ci set criticality = 'critical' where id = %s", e.zeta_app)
    sql(database, "update cmdb.ci set criticality = 'medium' where id = %s", e.alpha_app2)
    sql(database, "update cmdb.ci set criticality = 'low' where id = %s", e.alpha_app)
    alma = token(key, "alma", "product-owner")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        # it-esx fails: zeta-inst, then zeta-app (unit B, hidden), then alpha-app2 that depends on it.
        mine = ok(await api("GET", f"/cis/{e.it_esx}/criticality", token=alma))
        assert mine["effective_criticality"] == "medium"
        assert as_dict(mine["source"])["id"] == e.alpha_app2
        _assert_no_leak(e, "criticality", await api("GET", f"/cis/{e.it_esx}/criticality", token=alma))
        everything = ok(await api("GET", f"/cis/{e.it_esx}/criticality", token=admin))
        assert everything["effective_criticality"] == "critical"
        assert as_dict(everything["source"])["id"] == e.zeta_app
        assert (await api("GET", f"/cis/{e.zeta_app}/criticality", token=alma)).status == 404

    run(oidc(database), scenario, FakeIssuer([key]))


# --- CSV import ------------------------------------------------------------------------------------------------------


def test_csv_import_takes_a_criticality_column(database: str) -> None:
    async def scenario(api: Api) -> None:
        csv = "class,name,criticality\nbusiness_service,pay,Critical\napplication,shop,\n"
        result = ok(await api("POST", "/imports/cis?apply=true", body=csv, headers=ACTOR))
        assert result["created"] == 2
        page = ok(await api("GET", "/cis"))
        assert {as_dict(i)["name"]: as_dict(i)["criticality"] for i in items_of(page)} == {
            "pay": "critical",
            "shop": None,
        }

        again = "class,name,criticality\nbusiness_service,pay,critical\napplication,shop,low\n"
        result = ok(await api("POST", "/imports/cis?apply=true", body=again, headers=ACTOR))
        assert (result["unchanged"], result["updated"]) == (1, 1)

        wrong = "class,name,criticality\napplication,shop,urgent\n"
        rows = ok(await api("POST", "/imports/cis", body=wrong, headers=ACTOR))["rows"]
        assert isinstance(rows, list)
        row = as_dict(rows[0])
        assert row["action"] == "error"
        assert 'criticality: "urgent" is not one of: critical, high, medium, low' in str(row["messages"])

    run(open_mode(database), scenario)
    with pytest.raises(psycopg.errors.CheckViolation):
        sql(
            database,
            "insert into cmdb.attr_def (class_id, code, label, data_type) "
            "select id, 'criticality', 'Criticality', 'string' from cmdb.ci_class where code = 'application'",
        )


# --- Plan check on the large seed ------------------------------------------------------------------------------------

EFFECTIVE_MS = 5_000


def _inner_plans(
    conn: psycopg.Connection[tuple[object, ...]], name: str, ci: object, *, scoped: bool = False
) -> list[str]:
    """The plans inside cmdb.effective_criticality (EXPLAIN shows only a Function Scan), through auto_explain sent to
    the client as notices. Empty when auto_explain cannot be loaded (it needs a superuser and the contrib module); a
    failure then when CAIRN_CONTACTS_EXPLAIN asks for the plans. `scoped`: the call runs as cairn_scoped, with the
    scope already set in the transaction (auto_explain is set up before, as only a superuser may)."""
    notes: list[str] = []

    def keep(diag: psycopg.errors.Diagnostic) -> None:
        notes.append(diag.message_primary or "")

    loaded = True
    try:
        conn.execute(b"load 'auto_explain'")
        for setting in (
            b"set auto_explain.log_min_duration = 0",
            b"set auto_explain.log_analyze = on",
            b"set auto_explain.log_buffers = on",
            b"set auto_explain.log_nested_statements = on",
            b"set auto_explain.log_level = notice",
        ):
            conn.execute(setting)
    except psycopg.Error:
        conn.rollback()
        loaded = False
    if loaded:
        conn.add_notice_handler(keep)
        try:
            if scoped:
                conn.execute(b"set local role cairn_scoped")
            conn.execute(b"select * from cmdb.effective_criticality(%s)", (ci,))
        finally:
            conn.remove_notice_handler(keep)
        if scoped:
            conn.execute(b"reset role")
        conn.execute(b"reset auto_explain.log_min_duration")
    found = [f"-- inside the effective criticality of {name} (auto_explain)\n{n}" for n in notes if "plan:" in n]
    if not found and os.environ.get("CAIRN_CONTACTS_EXPLAIN"):
        pytest.fail("auto_explain unavailable (needs superuser and contrib)")
    return found


def test_effective_criticality_and_owned_items_on_the_large_seed(postgres: Postgres) -> None:
    """The effective criticality from the widest walk (a datacenter) and from an ESXi host, and the contact lists, on
    the large seed, as a trusted caller and as a scoped caller (role cairn_scoped, the scope of a unit). Set
    CAIRN_CONTACTS_EXPLAIN to a file name to keep the plans (docs/data-access.md rule 7)."""
    url = _new_database(postgres, "contacts_large")
    assert demo.load(url, large=True) >= 5_000
    plans: list[str] = []
    ids: dict[str, object] = {}
    with psycopg.connect(url) as conn:
        counted = conn.execute(b"select count(*) from cmdb.ci where criticality is not null").fetchone()
        assert counted is not None and counted[0] >= 180
        for name, expected in (("demo-big-dc-1", "critical"), ("demo-big-srv-0001", "critical")):
            row = conn.execute(b"select id from cmdb.ci where name = %s", (name,)).fetchone()
            assert row is not None
            start = time.perf_counter()
            got = conn.execute(store.CI_CRITICALITY.encode(), {"id": row[0]}).fetchone()
            elapsed = (time.perf_counter() - start) * 1000
            assert got is not None and as_dict(got[0])["effective_criticality"] == expected, got
            assert as_dict(got[0])["hidden_impacted"] == 0, got
            assert elapsed < EFFECTIVE_MS, f"{name}: {elapsed:.0f} ms"
            ids[name] = row[0]
            plan = conn.execute(
                b"explain (analyze, buffers) select * from cmdb.effective_criticality(%s)", (row[0],)
            ).fetchall()
            plans.append(f"-- effective criticality of {name}\n" + "\n".join(r[0] for r in plan))
            plans.extend(_inner_plans(conn, name, row[0]))
        person = conn.execute(
            b"select id from party.party where external_id = 'demo-person-cleo.placeholder'"
        ).fetchone()
        assert person is not None
        from cairn.party import store as party_store

        params = {"id": person[0], "kind": "person", "teams": True, "role": None}
        got = conn.execute(party_store.PARTY_CONTACTS.encode(), params).fetchone()
        assert got is not None and len(got[0]) >= 2
        plan = conn.execute(b"explain (analyze, buffers) " + party_store.PARTY_CONTACTS.encode(), params).fetchall()
        plans.append("-- contacts of a person, with their teams\n" + "\n".join(r[0] for r in plan))

        # The same as a scoped caller of Demo Finance (which owns the billing application of the person) that also
        # reads the organization of the person, and the shared ones, as rights.set_caller sets them (migration 0016).
        # The policies are computed once per statement (InitPlan).
        scope = conn.execute(
            b"select array_agg(o.id)::text from party.party o where o.kind = 'organization' "
            b"and (o.shared_read or o.external_id = 'demo-org-finance' "
            b"     or o.id = (select p.parent_id from party.party p where p.id = %s))",
            (person[0],),
        ).fetchone()
        assert scope is not None and scope[0]
        for setting, value in (("cairn.read_orgs", scope[0]), ("cairn.covered_orgs", scope[0])):
            conn.execute(b"select set_config(%s, %s, true)", (setting, value))
        conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
        for name, ci in ids.items():
            conn.execute(b"set local role cairn_scoped")
            start = time.perf_counter()
            got = conn.execute(store.CI_CRITICALITY.encode(), {"id": ci}).fetchone()
            elapsed = (time.perf_counter() - start) * 1000
            assert elapsed < EFFECTIVE_MS, f"{name}, scoped: {elapsed:.0f} ms"
            plan = conn.execute(b"explain (analyze, buffers) " + store.CI_CRITICALITY.encode(), {"id": ci}).fetchall()
            conn.execute(b"reset role")
            answer = as_dict(got[0]) if got is not None and got[0] is not None else None
            # The walk from the data centre reaches items of other units: counted, not named.
            assert answer is not None and (name != "demo-big-dc-1" or int(str(answer["hidden_impacted"])) > 0), answer
            plans.append(
                f"-- criticality answer of {name} as a scoped caller ({elapsed:.1f} ms): {json.dumps(answer)}\n"
                + "\n".join(r[0] for r in plan)
            )
            plans.extend(_inner_plans(conn, f"{name}, scoped", ci, scoped=True))
        conn.execute(b"set local role cairn_scoped")
        got = conn.execute(party_store.PARTY_CONTACTS.encode(), params).fetchone()
        assert got is not None and len(got[0]) >= 2
        plan = conn.execute(b"explain (analyze, buffers) " + party_store.PARTY_CONTACTS.encode(), params).fetchall()
        conn.execute(b"reset role")
        plan_text = "\n".join(r[0] for r in plan)
        assert "InitPlan" in plan_text, plan_text
        plans.append("-- contacts of a person, with their teams, as a scoped caller\n" + plan_text)
    out = os.environ.get("CAIRN_CONTACTS_EXPLAIN")
    if out:
        Path(out).write_text("\n\n".join(plans) + "\n", encoding="utf-8")


# --- Review fixes: what the effective criticality does not count, and changes at the same time ----------------------


def test_effective_criticality_says_how_many_impacted_items_it_does_not_count(database: str, key: TestKey) -> None:
    """A scoped caller gets the masked value and the number of impacted CIs it may not read (as the `hidden` count of
    the impact); an administrator gets the true value and 0. No hidden item is named."""
    e = build(database)
    sql(database, "update cmdb.ci set criticality = 'critical' where id = %s", e.zeta_app)
    sql(database, "update cmdb.ci set criticality = 'medium' where id = %s", e.alpha_app2)
    alma = token(key, "alma", "product-owner")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        mine = ok(await api("GET", f"/cis/{e.it_esx}/criticality", token=alma))
        impact = ok(await api("GET", f"/cis/{e.it_esx}/impact?max_depth=50", token=alma))
        assert mine["effective_criticality"] == "medium"
        assert mine["hidden_impacted"] == 2 == impact["hidden"], (mine, impact)  # zeta-inst and zeta-app
        _assert_no_leak(e, "criticality", await api("GET", f"/cis/{e.it_esx}/criticality", token=alma))
        everything = ok(await api("GET", f"/cis/{e.it_esx}/criticality", token=admin))
        assert everything["effective_criticality"] == "critical" and everything["hidden_impacted"] == 0
        # Nothing hidden below alpha-app2: 0, and the field is always there.
        assert ok(await api("GET", f"/cis/{e.alpha_app2}/criticality", token=alma))["hidden_impacted"] == 0

    run(oidc(database), scenario, FakeIssuer([key]))


def _wait_until_blocked(url: str, pid: int) -> bool:
    """True when backend `pid` waits for a lock (within 5 s)."""
    with psycopg.connect(url, autocommit=True) as watch:
        for _ in range(100):
            row = watch.execute(b"select wait_event_type from pg_stat_activity where pid = %s", (pid,)).fetchone()
            if row is not None and row[0] == "Lock":
                return True
            time.sleep(0.05)
    return False


def _add_contact_while(url: str, first: str, first_params: tuple[object, ...], ci: str, party: str) -> Exception:
    """Run `first` in a transaction, then add a contact in another one before the first commits. The contact must
    wait for the first transaction (row lock), then be refused. Returns the error of the contact."""
    errors: list[Exception] = []
    with psycopg.connect(url) as one, psycopg.connect(url) as two:
        one.execute(b"select cmdb.begin_change('test', 'first')")
        one.execute(first.encode(), first_params)
        two.execute(b"select cmdb.begin_change('test', 'second')")
        pid = two.info.backend_pid

        def add() -> None:
            try:
                two.execute(
                    b"insert into party.ci_contact (ci_id, party_id, role) values (%s, %s, 'owner')", (ci, party)
                )
                two.commit()
            except psycopg.Error as error:
                two.rollback()
                errors.append(error)

        worker = threading.Thread(target=add)
        worker.start()
        blocked = _wait_until_blocked(url, pid)
        one.commit()
        worker.join(10)
        assert not worker.is_alive()
        assert blocked, "the contact did not wait for the other transaction"
    assert len(errors) == 1, "the contact was added"
    return errors[0]


def test_a_contact_added_while_its_item_is_deleted_is_refused(database: str) -> None:
    async def scenario(api: Api) -> tuple[str, str]:
        return await _ci(api, "shop", "application"), await _id(api, "/people", {"name": "Pat Sample"})

    app, pat = run(open_mode(database), scenario)
    error = _add_contact_while(database, "update cmdb.ci set deleted_at = now() where id = %s", (app,), app, pat)
    assert "the item is deleted" in str(error), error
    with psycopg.connect(database) as conn:
        assert conn.execute(b"select count(*) from party.ci_contact").fetchone() == (0,)


def test_a_contact_added_while_its_person_is_made_inactive_is_refused(database: str) -> None:
    async def scenario(api: Api) -> tuple[str, str]:
        return await _ci(api, "shop", "application"), await _id(api, "/people", {"name": "Pat Sample"})

    app, pat = run(open_mode(database), scenario)
    error = _add_contact_while(database, "update party.party set active = false where id = %s", (pat,), app, pat)
    assert "inactive" in str(error), error
    with psycopg.connect(database) as conn:
        assert conn.execute(b"select count(*) from party.ci_contact").fetchone() == (0,)
