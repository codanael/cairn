"""Tenancy, step 3 (ADR 0017): the fixes of the security review of read isolation (migration 0016).

- Organizations are changed by administrators only while the check of writes is on: a move in the tree would widen
  the scope of an importer (a shared organization moved under their own, their own detached to the root).
- The CSV organization resolver starts the tree at the first organization the caller sees.
- Relationship and party versions keep the organizations of their write time: a version written in another
  organization stays hidden after a move.
- A duplicate account or id answers 409 without the value; definer functions search pg_temp last; the migration says
  what a DBA must do when the role exists but cannot be granted.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import re
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import DEFINER_FUNCTIONS, _new_database, build, items, ok, scalar, token

ROOT = Path(__file__).resolve().parents[1]
HEADERS = {"X-Change-Reason": "rls review"}
ORG_ADMIN_ONLY = "only an administrator can create, change or delete an organization"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("rls-review-key")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "rlsreview")


def _org(url: str, org: str) -> tuple[str, str | None, int]:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"select name, parent_id::text, row_version from party.party where id = %s", (org,)
        ).fetchone()
    assert row is not None
    return row[0], row[1], row[2]


def test_a_scoped_importer_cannot_move_rename_or_create_organizations(database: str, key: TestKey) -> None:
    e = build(database)
    importer = token(key, "alma", "importer")
    writer = token(key, "alma", "product-owner")
    before = {org: _org(database, org) for org in (e.it, e.retail)}

    async def scenario(api: Api) -> None:
        tries = [
            (e.it, {"parent_id": e.retail}),  # a shared organization moved under their own
            (e.retail, {"parent_id": None}),  # their own organization detached to the root
            (e.retail, {"name": "Zeta Health"}),  # a rename: a name taken elsewhere ...
            (e.retail, {"name": "Nothing Here"}),  # ... answers the same as a free one
            (e.retail, {"active": False}),
        ]
        for org, body in tries:
            reply = await api("PATCH", f"/organizations/{org}", token=importer, headers=HEADERS, body=body)
            assert reply.status == 403, (body, reply.body)
            assert ORG_ADMIN_ONLY in str(as_dict(reply.body)["detail"])
        for body in ({"name": "Root X"}, {"name": "Alpha Shop", "parent_id": e.retail}):
            reply = await api("POST", "/organizations", token=importer, headers=HEADERS, body=body)
            assert reply.status == 403, (body, reply.body)
            assert ORG_ADMIN_ONLY in str(as_dict(reply.body)["detail"])
        # The shared server stays out of reach of the unit.
        reply = await api("PATCH", f"/cis/{e.it_esx}", token=writer, headers=HEADERS, body={"name": "it-esx-2"})
        assert reply.status == 403, reply.body
        # Teams and people of their own organization stay theirs to change.
        ok(await api("PATCH", f"/teams/{e.alpha_team}", token=importer, headers=HEADERS, body={"name": "Team A"}))

    run(oidc(database), scenario, FakeIssuer([key]))
    assert {org: _org(database, org) for org in (e.it, e.retail)} == before


def test_an_administrator_still_manages_organizations(database: str, key: TestKey) -> None:
    e = build(database)
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        moved = ok(await api("PATCH", f"/organizations/{e.it}", token=admin, headers=HEADERS,
                             body={"parent_id": e.retail}))  # fmt: skip
        assert moved["parent_id"] == e.retail
        root = ok(await api("PATCH", f"/organizations/{e.it}", token=admin, headers=HEADERS, body={"parent_id": None}))
        assert root["parent_id"] is None
        renamed = ok(await api("PATCH", f"/organizations/{e.retail}", token=admin, headers=HEADERS,
                               body={"name": "Alpha Stores"}))  # fmt: skip
        assert renamed["name"] == "Alpha Stores"
        ok(await api("POST", "/organizations", token=admin, headers=HEADERS,
                     body={"name": "Alpha Shop", "parent_id": e.retail}), 201)  # fmt: skip

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_csv_import_of_a_unit_user_finds_their_organization_and_the_shared_one(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    csv = (
        "class,name,organization\n"
        "application,alpha-x,Alpha Retail\n"
        "application,alpha-y,alpha retail\n"
        "application,alpha-z,IT Shared\n"
        "application,alpha-w,Omega Group/Alpha Retail\n"
        "application,alpha-v,Zeta Health\n"
    )

    async def scenario(api: Api) -> None:
        rows = {
            int(str(r["line"])): r
            for r in items_of(ok(await api("POST", "/imports/cis", token=alma, headers=HEADERS, body=csv)))
        }
        assert rows[2]["action"] == "create" and rows[2]["messages"] == [], rows[2]
        assert rows[3]["action"] == "create", rows[3]
        # The shared organization is found: the row fails on the write scope, not as an unknown organization.
        assert rows[4]["action"] == "error" and "unknown organization" not in json.dumps(rows[4]["messages"]), rows[4]
        # A path starts at the first organization the caller sees; hidden ones are unknown, as names that do not exist.
        assert rows[5]["messages"] == ['unknown organization "Omega Group/Alpha Retail"'], rows[5]
        assert rows[6]["messages"] == ['unknown organization "Zeta Health"'], rows[6]
        result = ok(await api("POST", "/imports/cis?apply=true", token=alma, headers=HEADERS,
                              body="class,name,organization\napplication,alpha-x,Alpha Retail\n"))  # fmt: skip
        assert result["created"] == 1

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select org_id::text from cmdb.ci where name = 'alpha-x'") == e.retail


def items_of(body: dict[str, object]) -> list[dict[str, object]]:
    rows = body["rows"]
    assert isinstance(rows, list)
    return [as_dict(r) for r in rows]


def test_relationship_versions_written_in_another_organization_stay_hidden_after_a_move(
    database: str, key: TestKey
) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    olga = token(key, "olga", "product-owner")  # overseer of both units

    async def scenario(api: Api) -> None:
        ok(await api("PATCH", f"/cis/{e.zeta_inst}", token=olga, headers=HEADERS, body={"organization_id": e.retail}))
        # zeta-inst runs on it-esx (shared): the relationship is visible now, its versions written in unit B are not.
        history = items(await api("GET", f"/cis/{e.zeta_inst}/history", token=alma))
        assert {str(v["entity_id"]) for v in history if v["kind"] == "relationship"}.isdisjoint(e.zeta_rels), history
        assert "zeta setup" not in json.dumps(history)
        link = {"rel_type": "contains", "source_id": e.alpha_app, "target_id": e.zeta_inst}
        rel = ok(await api("POST", "/relationships", token=olga, headers=HEADERS, body=link), 201)
        history = items(await api("GET", f"/cis/{e.zeta_inst}/history", token=alma))
        assert rel["id"] in {str(v["entity_id"]) for v in history if v["kind"] == "relationship"}

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select source_org_id::text, target_org_id::text from cmdb.ci_rel_history where rel_id = %s",
            (e.zeta_rels[0],),
        ).fetchall()
    assert rows == [(e.health, e.it)]


def test_party_versions_written_in_another_organization_stay_hidden_after_a_move(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "importer")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        assert (await api("GET", f"/parties/{e.zelda}/history", token=alma)).status == 404
        ok(await api("PATCH", f"/people/{e.zelda}", token=admin, headers=HEADERS,
                     body={"organization_id": e.retail, "name": "Zoe Moved"}))  # fmt: skip
        history = items(await api("GET", f"/parties/{e.zelda}/history", token=alma))
        party_versions = [v["version"] for v in history if v["entity"] == "party"]
        assert party_versions == [2], history  # not the first version, written in unit B
        text = json.dumps(history)
        assert "zeta" not in text.lower() and e.health not in text, history
        # Her membership in Alpha Team was written while she belonged to unit B: hidden too.
        assert [v for v in history if v["entity"] == "team_member"] == [], history
        # Alma's own versions stay visible.
        own = items(await api("GET", f"/parties/{e.alma}/history", token=alma))
        assert any(v["entity"] == "party" and v["version"] == 1 for v in own)

    run(oidc(database), scenario, FakeIssuer([key]))


def test_an_impact_reason_names_a_hidden_item_once(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        impact = ok(await api("GET", f"/cis/{e.it_esx}/impact", token=alma))
        reasons = [str(i["reason"]) for i in items_of_impact(impact) if i["reason"] is not None]
        # alpha-app2 depends on zeta-app, which contains zeta-inst on the failed server.
        assert "an item of another organization: no high availability" in reasons, reasons
        assert all(r.count("an item of another organization") <= 1 for r in reasons), reasons

    run(oidc(database), scenario, FakeIssuer([key]))


def items_of_impact(body: dict[str, object]) -> list[dict[str, object]]:
    found = body["impacted"]
    assert isinstance(found, list)
    return [as_dict(i) for i in found]


def test_a_duplicate_account_or_id_answers_409_without_the_value(database: str, key: TestKey) -> None:
    e = build(database)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(b"update party.party set username = 'zelda.z', external_id = 'HR-7' where id = %s", (e.zelda,))
    importer = token(key, "alma", "importer")

    async def scenario(api: Api) -> None:
        for field, value in (("username", "zelda.z"), ("external_id", "HR-7")):
            body = {"name": f"Person {field}", "organization_id": e.retail, field: value}
            reply = await api("POST", "/people", token=importer, headers=HEADERS, body=body)
            assert reply.status == 409, reply.body
            assert value.lower() not in json.dumps(reply.body).lower()

    run(oidc(database), scenario, FakeIssuer([key]))


def test_every_definer_function_searches_pg_temp_last(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select n.nspname || '.' || p.proname, p.proconfig"
            b" from pg_proc p join pg_namespace n on n.oid = p.pronamespace"
            b" where p.prosecdef and n.nspname in ('cmdb', 'party', 'rights', 'audit', 'jobs', 'public')"
        ).fetchall()
    assert {name for name, _ in rows} == DEFINER_FUNCTIONS
    for name, config in rows:
        paths = [c for c in config or [] if c.startswith("search_path=")]
        assert len(paths) == 1 and re.fullmatch(r"search_path=.*, pg_temp", paths[0]), (name, config)


def test_the_migration_says_what_to_do_when_it_may_not_grant_the_role(postgres: Postgres) -> None:
    """cairn_scoped exists (made by a DBA, or for another database), and the Cairn user has no ADMIN option on it."""
    sql = (ROOT / "src/cairn/migrations/0016_read_isolation.sql").read_text(encoding="utf-8")
    match = re.search(r"^do \$\$\n.*?^end \$\$;", sql, re.S | re.M)
    assert match is not None
    block = match.group(0)
    user = f"rls_review_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}&dbname=postgres"
    with psycopg.connect(base, autocommit=True) as conn:
        conn.execute(
            b"do $$ begin if not exists (select 1 from pg_roles where rolname = 'cairn_scoped') then "
            b"create role cairn_scoped nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;"
            b" end if; end $$"
        )
        conn.execute(f'create role "{user}" login'.encode())
    try:
        with psycopg.connect(f"{base}&user={user}") as conn, pytest.raises(psycopg.errors.RaiseException) as caught:
            conn.execute(block.encode())
        diag = caught.value.diag
        assert (
            diag.message_primary
            == f"the database role cairn_scoped is not granted to {user}, and {user} may not grant it"
        )
        assert diag.message_hint is not None and "grant cairn_scoped to" in diag.message_hint
    finally:
        with psycopg.connect(base, autocommit=True) as conn:
            conn.execute(f'drop role "{user}"'.encode())
