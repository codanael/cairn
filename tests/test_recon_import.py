"""Reconciliation, step 7: the mapped CSV import on the engine (roadmap 4.4, part 1, ADR 0033, migration 0038).

A CSV file sent to a source of the kind `file` becomes a run in mode review: upload, map the columns, plan (a dry run),
read the plan, then approve it all or nothing (`atomic`) or in batches.

- A file in the old format needs no mapping and gives the same items as the old endpoint (`POST /imports/cis`).
- A file with other column names works after mapping.
- A unit user's import stays inside their write scope; the `organization` column sets the owner.
- Atomic apply with one bad row writes nothing.
- The old endpoints are untouched (tests/test_csv_import.py passes unchanged).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import get_run, items, new_org, ok, process, refused, scalar, user
from test_tenancy_rls import build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon import test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-import-key-1")


def fresh(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield fresh(postgres, "recon_import")


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


def sql(url: str, text: str, *params: object) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('test')")
        conn.execute(text.encode(), params)


# Every live item as the old import and the new one would write it: class, name, lifecycle, attributes, owner, and
# identifiers.
ITEMS = """
select k.code, c.name, c.lifecycle, c.attrs, o.name,
       (select coalesce(string_agg(i.kind || '=' || i.value, ',' order by i.kind, i.value), '')
        from cmdb.ci_identifier i where i.ci_id = c.id)
from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id join party.organization_info o on o.id = c.org_id
where c.deleted_at is null and c.name like %s
order by c.name
"""


async def upload(
    api: Api, csv: str, code: str = "manual-import", token: str | None = None, query: str = ""
) -> dict[str, object]:
    reply = await api(
        "POST", f"/sources/{code}/files{'?' + query if query else ''}", body=csv,
        headers=None if token else ACTOR, token=token,
    )  # fmt: skip
    return ok(reply, 201)


def run_id(found: dict[str, object]) -> int:
    return int(str(as_dict(found["run"])["id"]))


async def plan(api: Api, url: str, rid: int, token: str | None = None) -> dict[str, object]:
    """Plan the run of a file and run its job: it waits at `planned` for the person."""
    ok(await api("POST", f"/sync-runs/plan?run_id={rid}", headers=None if token else ACTOR, token=token))
    assert await process(url) >= 1
    planned = await get_run(api, rid, token)
    assert planned["state"] == "planned", planned
    return planned


async def approve(api: Api, url: str, rid: int, atomic: bool, token: str | None = None) -> dict[str, object]:
    query = f"run_id={rid}&atomic={'true' if atomic else 'false'}"
    approved = ok(await api("POST", f"/sync-runs/approve?{query}", headers=None if token else ACTOR, token=token))
    assert approved["state"] == "loaded" and approved["atomic"] is atomic
    assert await process(url) >= 1
    return await get_run(api, rid, token)


def targets(found: dict[str, object]) -> dict[str, str | None]:
    return {str(as_dict(r)["target"]): as_dict(r)["from_field"] for r in found["rows"]}  # type: ignore[union-attr,misc]


# --- AC1: the old format needs no mapping and gives the same items -------------------------------------------------

OLD_FORMAT = (
    "class,name,lifecycle,organization,cpu_count,identifier:serial_number\n"
    "server,imp-srv,active,Retail,4,SN-IMP-1\n"
    "virtual_machine,imp-vm,,,2,\n"
)


def test_ac1_a_file_in_the_old_format_needs_no_mapping_and_gives_the_same_items(postgres: Postgres) -> None:
    old_db, new_db = fresh(postgres, "recon_import_old"), fresh(postgres, "recon_import_new")

    async def old_way(api: Api) -> None:
        await new_org(api, "Retail")
        reply = await api("POST", "/imports/cis?apply=true", body=OLD_FORMAT, headers=ACTOR)
        assert ok(reply)["created"] == 2
        changed = "class,name,cpu_count\nserver,imp-srv,8\n"
        assert ok(await api("POST", "/imports/cis?apply=true", body=changed, headers=ACTOR))["updated"] == 1

    async def new_way(api: Api) -> None:
        await new_org(api, "Retail")
        found = await upload(api, OLD_FORMAT)
        rid = run_id(found)
        # The columns named as in the old format are mapped on their own.
        assert targets(found) == {
            "class": "class", "name": "name", "lifecycle": "lifecycle", "organization": "organization",
            "attr:cpu_count": "cpu_count", "identifier:serial_number": "identifier:serial_number",
        }  # fmt: skip
        assert found["header"] == [
            "class",
            "name",
            "lifecycle",
            "organization",
            "cpu_count",
            "identifier:serial_number",
        ]
        assert len(found["samples"]) == 2  # type: ignore[arg-type]
        assert as_dict(found["run"])["state"] == "open" and as_dict(found["run"])["file"] is True
        planned = await plan(api, new_db, rid)
        assert "mode review" in str(planned["stop_reason"])
        assert {k: v["action"] for k, v in (await items(api, rid)).items()} == {
            f"{rid}:2": "create",
            f"{rid}:3": "create",
        }
        assert scalar(new_db, "select count(*) from cmdb.ci where name like 'imp-%%'") == 0  # a dry run
        done = await approve(api, new_db, rid, atomic=True)
        assert done["state"] == "done", done
        assert as_dict(done["counts"])["created"] == 2

        # The next file changes an item that exists: it is found by its class and name, as the old import does.
        again = run_id(await upload(api, "class,name,cpu_count\nserver,imp-srv,8\n"))
        await plan(api, new_db, again)
        planned_items = await items(api, again)
        assert planned_items[f"{again}:2"]["action"] == "update" and planned_items[f"{again}:2"]["matched_by"] == "name"
        assert (await approve(api, new_db, again, atomic=False))["state"] == "done"

    run(open_mode(old_db), old_way)
    run(open_mode(new_db), new_way)
    assert rows(new_db, ITEMS, "imp-%") == rows(old_db, ITEMS, "imp-%")
    assert len(rows(new_db, ITEMS, "imp-%")) == 2
    # An edit by hand: change sets of origin csv by the person, and manual claims with the person as the actor.
    assert rows(
        new_db,
        "select distinct s.origin, s.actor from cmdb.ci_history h join cmdb.change_set s on s.id = h.change_set_id "
        "join cmdb.ci c on c.id = h.ci_id where c.name like 'imp-%%'",
    ) == [("csv", "ada")]
    assert rows(
        new_db,
        "select distinct s.code, x.actor from recon.ci_attr_claim x join recon.source s on s.id = x.source_id "
        "join cmdb.ci c on c.id = x.ci_id where c.name like 'imp-%%'",
    ) == [("manual", "ada")]
    # The records of an import by hand say nothing after their run: they never count as a source that sees an item.
    assert (
        scalar(
            new_db,
            "select count(*) from recon.source_record x join recon.source s on s.id = x.source_id "
            "where s.code = 'manual-import' and x.dropped_run is null",
        )
        == 0
    )


# --- AC2: other column names, after mapping ------------------------------------------------------------------------


def test_ac2_a_file_with_other_column_names_works_after_mapping(database: str) -> None:
    csv = "Host Name;Serial;CPUs\nimp-web-1;S-001;4\nimp-web-2; S-002 ;8\n"
    mapping = [
        {"record_type": "row", "target": "class", "transform": "const", "transform_arg": "server"},
        {"record_type": "row", "target": "name", "from_field": "host name", "transform": "trim", "may_create": True},
        {"record_type": "row", "target": "identifier:serial_number", "from_field": "serial", "transform": "trim"},
        {"record_type": "row", "target": "attr:cpu_count", "from_field": "cpus"},
    ]

    async def scenario(api: Api) -> None:
        found = await upload(api, csv)
        rid = run_id(found)
        assert found["header"] == ["host name", "serial", "cpus"] and found["rows"] == []
        # Planned without a mapping: no row has a class.
        await plan(api, database, rid)
        assert {v["action"] for v in (await items(api, rid)).values()} == {"error"}
        assert "the record has no class" in str(next(iter((await items(api, rid)).values()))["messages"])

        # Mapped while the plan waits: the run is planned again, and saved on the source for the next file.
        mapped = ok(
            await api("PUT", f"/sync-runs/mapping?run_id={rid}", body={"rows": mapping, "save": True}, headers=ACTOR)
        )
        assert as_dict(mapped["run"])["state"] == "loaded"
        assert await process(database) >= 1
        assert (await get_run(api, rid))["state"] == "planned"
        assert {v["action"] for v in (await items(api, rid)).values()} == {"create"}
        assert (await approve(api, database, rid, atomic=False))["state"] == "done"
        assert rows(database, ITEMS, "imp-web-%") == [
            ("server", "imp-web-1", "planned", {"cpu_count": 4}, "IT department", "serial_number=S-001"),
            ("server", "imp-web-2", "planned", {"cpu_count": 8}, "IT department", "serial_number=S-002"),
        ]
        # The next file with these columns gets the saved mapping.
        assert len(ok(await api("GET", "/sources/manual-import/mapping"))["rows"]) == 4  # type: ignore[arg-type]
        nxt = await upload(api, "Host Name;Serial;CPUs\nimp-web-1;S-001;16\n")
        assert targets(nxt)["attr:cpu_count"] == "cpus"
        nrid = run_id(nxt)
        await plan(api, database, nrid)
        # Found by its serial number now (the identification rules come first).
        assert (await items(api, nrid))[f"{nrid}:2"]["matched_by"] == "serial_number"
        ok(await api("POST", f"/sync-runs/cancel?run_id={nrid}", headers=ACTOR))

        # A mapping that names what does not exist is refused.
        other = run_id(await upload(api, csv))
        bad = [{"record_type": "row", "target": "attr:no_such_attribute", "from_field": "cpus"}]
        refused(
            await api("PUT", f"/sync-runs/mapping?run_id={other}", body={"rows": bad}, headers=ACTOR),
            422,
            "unknown attribute",
        )

    run(open_mode(database), scenario)


# --- AC3: a unit user's import stays inside their write scope -------------------------------------------------------


def test_ac3_a_unit_users_import_stays_inside_their_write_scope_and_the_organization_column_sets_the_owner(
    database: str, key: TestKey
) -> None:
    e = build(database)
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")
    rita = user(key, "rita", "risk-manager")
    csv = (
        "class,name,organization\n"
        "application,ac3-own,\n"
        "application,ac3-named,Alpha Retail\n"
        "application,ac3-health,Zeta Health\n"
        "application,ac3-shared,IT Shared\n"
        "application,alpha-app,IT Shared\n"
    )

    async def scenario(api: Api) -> None:
        found = await upload(api, csv, token=alma)
        rid = run_id(found)
        # Another person imports at the same time: runs of the import by hand do not wait for each other.
        other = run_id(await upload(api, "class,name\napplication,ac3-zeta\n", token=zelda))
        # Each one reads only their own run.
        assert ok(await api("GET", f"/sync-runs?run_id={rid}", token=zelda))["items"] == []
        refused(await api("GET", f"/sync-runs/file?run_id={rid}", token=zelda), 404)
        refused(await api("POST", f"/sync-runs/plan?run_id={rid}", token=zelda), 404)
        refused(await api("POST", "/sources/manual-import/files", body=csv, token=rita), 403, "do not allow")

        await plan(api, database, rid, alma)
        plan_items = {str(v["name"]): v for v in (await items(api, rid, alma)).values()}
        assert plan_items["ac3-own"]["action"] == "create"
        assert as_dict(plan_items["ac3-own"]["organization"])["id"] == e.retail  # alma's only write grant
        assert plan_items["ac3-named"]["action"] == "create"
        # Health is hidden from alma: unknown. IT Shared is readable, not writable.
        assert plan_items["ac3-health"]["action"] == "error"
        assert "unknown organization" in str(plan_items["ac3-health"]["messages"])
        assert plan_items["ac3-shared"]["action"] == "error"
        assert "no write access" in str(plan_items["ac3-shared"]["messages"])
        assert plan_items["alpha-app"]["action"] == "error" and plan_items["alpha-app"]["matched_by"] == "name"
        refused(await api("POST", f"/sync-runs/approve?run_id={rid}", token=zelda), 404)
        # All or nothing refuses a plan with errors; in batches, the rows inside the scope are written.
        done = await approve(api, database, rid, atomic=False, token=alma)
        assert done["state"] == "done", done
        assert as_dict(done["counts"])["created"] == 2

        await plan(api, database, other, zelda)
        assert (await approve(api, database, other, atomic=True, token=zelda))["state"] == "done"

    run(oidc(database), scenario, FakeIssuer([key]))
    owners = dict(
        rows(
            database,
            "select c.name, o.name from cmdb.ci c join party.organization_info o on o.id = c.org_id "
            "where c.name like 'ac3-%%' or c.name = 'alpha-app'",
        )
    )
    assert owners == {
        "ac3-own": "Alpha Retail", "ac3-named": "Alpha Retail", "alpha-app": "Alpha Retail", "ac3-zeta": "Zeta Health"
    }  # fmt: skip
    assert rows(
        database,
        "select distinct s.actor, s.origin from cmdb.ci_history h join cmdb.change_set s on s.id = h.change_set_id "
        "join cmdb.ci c on c.id = h.ci_id where c.name in ('ac3-own', 'ac3-named')",
    ) == [("alma", "csv")]


# --- AC4: all or nothing --------------------------------------------------------------------------------------------


def test_ac4_atomic_apply_with_one_bad_row_writes_nothing(database: str) -> None:
    # Two new servers with the same serial number: the plan cannot see it, the uniqueness rule refuses the second.
    csv = "class,name,identifier:serial_number\nserver,ac4-a,SN-SAME\nserver,ac4-b,SN-SAME\nserver,ac4-c,SN-OTHER\n"

    async def scenario(api: Api) -> None:
        sql(database, "select cmdb.uniqueness_rule_create('server', 'serial_number', null, 'global')")
        history = scalar(database, "select count(*) from cmdb.ci_history")
        rid = run_id(await upload(api, csv))
        await plan(api, database, rid)
        assert {v["action"] for v in (await items(api, rid)).values()} == {"create"}
        failed = await approve(api, database, rid, atomic=True)
        assert failed["state"] == "failed", failed
        assert "1 records were refused: nothing was written" in str(failed["message"])
        assert scalar(database, "select count(*) from cmdb.ci where name like 'ac4-%%'") == 0
        assert scalar(database, "select count(*) from cmdb.ci_history") == history
        assert scalar(database, "select count(*) from cmdb.ci_identifier where value like 'SN-%%'") == 0
        bad = [v for v in (await items(api, rid)).values() if v["result"] == "error"]
        assert len(bad) == 1 and bad[0]["messages"], bad

        # A plan with an error: all or nothing writes nothing either.
        broken = run_id(await upload(api, "class,name\nserver,ac4-d\nno_such_class,ac4-e\n"))
        await plan(api, database, broken)
        failed = await approve(api, database, broken, atomic=True)
        assert failed["state"] == "failed" and "1 records have errors" in str(failed["message"])
        assert scalar(database, "select count(*) from cmdb.ci where name like 'ac4-%%'") == 0

        # The same file in batches: the other rows are written, the bad one is reported.
        again = run_id(await upload(api, csv))
        await plan(api, database, again)
        done = await approve(api, database, again, atomic=False)
        assert done["state"] == "done" and as_dict(done["counts"])["created"] == 2
        assert as_dict(done["counts"])["failed"] == 1
        assert scalar(database, "select count(*) from cmdb.ci where name like 'ac4-%%'") == 2

    run(open_mode(database), scenario)


# --- AC5: the old endpoints are untouched ---------------------------------------------------------------------------


def test_ac5_the_old_endpoints_keep_their_contract(database: str) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("POST", "/imports/cis", body="class,name\nserver,ac5-old\n", headers=ACTOR)
        assert ok(reply) == {
            "applied": False, "total": 1, "created": 1, "updated": 0, "unchanged": 0, "errors": 0,
            "rows": [{"line": 2, "action": "create", "id": None, "item": "server ac5-old", "messages": []}],
        }  # fmt: skip
        assert ok(await api("POST", "/imports/cis?apply=true", body="class,name\nserver,ac5-old\n", headers=ACTOR))[
            "applied"
        ]
        # It made no run of the engine.
        assert scalar(database, "select count(*) from recon.run") == 0

    run(open_mode(database), scenario)


# --- Named file sources, rules of the flow --------------------------------------------------------------------------


def test_a_named_file_source_keys_its_rows_and_its_first_run_waits_for_an_administrator(database: str) -> None:
    mapping = [
        {"record_type": "row", "target": "class", "transform": "const", "transform_arg": "server"},
        {"record_type": "row", "target": "name", "from_field": "host", "may_create": True},
        {"record_type": "row", "target": "attr:cpu_count", "from_field": "cpu"},
    ]

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Finance")
        body = {"code": "finance-assets", "label": "Finance assets", "kind": "file", "organization_id": org}
        ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)
        ok(await api("PUT", "/sources/finance-assets/mapping", body={"rows": mapping}, headers=ACTOR))
        first = await upload(api, "asset,host,cpu\nA-1,fin-1,2\nA-2,fin-2,4\n", "finance-assets", query="key=Asset")
        rid = run_id(first)
        assert first["key_column"] == "asset" and targets(first)["attr:cpu_count"] == "cpu"
        # One run of a named source at a time.
        refused(await api("POST", "/sources/finance-assets/files", body="asset,host\nA-9,x\n", headers=ACTOR), 422)
        planned = await plan(api, database, rid)
        assert "first run" in str(planned["stop_reason"])
        assert set(await items(api, rid)) == {"A-1", "A-2"}
        assert (await approve(api, database, rid, atomic=True))["state"] == "done"
        assert rows(
            database,
            "select distinct s.actor, s.origin from cmdb.ci_history h join cmdb.change_set s on s.id = h.change_set_id "
            "join cmdb.ci c on c.id = h.ci_id where c.name like 'fin-%%'",
        ) == [("source:finance-assets", "sync")]

        # The next file: the same key is the same item (its name changed), and it waits for the person again.
        nxt = run_id(await upload(api, "asset,host,cpu\nA-1,fin-1-new,2\n", "finance-assets", query="key=asset"))
        await plan(api, database, nxt)
        planned_items = await items(api, nxt)
        assert planned_items["A-1"]["action"] == "update" and planned_items["A-1"]["matched_by"] == "sticky"
        assert (await approve(api, database, nxt, atomic=False))["state"] == "done"
        assert scalar(database, "select count(*) from cmdb.ci where name = 'fin-1-new'") == 1

        # Keys must be there and unique.
        refused(
            await api("POST", "/sources/finance-assets/files?key=asset", body="asset,host\nA-1,a\nA-1,b\n",
                      headers=ACTOR),
            422, "more than one line",
        )  # fmt: skip
        refused(
            await api("POST", "/sources/finance-assets/files?key=nope", body="asset,host\nA-1,a\n", headers=ACTOR),
            422, "not in the file",
        )  # fmt: skip

    run(open_mode(database), scenario)


def test_files_go_only_to_file_sources_and_the_import_by_hand_takes_only_files(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Ops")
        body = {"code": "feed", "label": "Feed", "kind": "push", "organization_id": org}
        ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)
        refused(await api("POST", "/sources/feed/files", body="class,name\nserver,x\n", headers=ACTOR), 422, "files")
        refused(await api("POST", "/sources/nothing/files", body="class,name\nserver,x\n", headers=ACTOR), 404)
        refused(await api("POST", "/sources/manual-import/runs", body={}, headers=ACTOR), 422)
        with pytest.raises(psycopg.DatabaseError, match="CSV files only"):
            sql(
                database,
                "insert into recon.run (source_id, run_as_roles, started_by) "
                "select id, '{importer}', 'test' from recon.source where code = 'manual-import'",
            )
        refused(
            await api("POST", "/sources/manual-import/files?key=name", body="class,name\nserver,x\n", headers=ACTOR),
            422, "no key column",
        )  # fmt: skip
        refused(await api("POST", "/sources/manual-import/files", body="class,name\n", headers=ACTOR), 422, "no rows")
        # A push run cannot be applied all or nothing, and an unknown run is 404.
        refused(await api("GET", "/sync-runs/file?run_id=999999"), 404)
        manual = ok(await api("GET", "/sources/manual-import"))
        assert manual["kind"] == "file" and manual["organization"] is None and manual["first_run_approved"] is True
        refused(
            await api("PATCH", "/sources/manual-import", body={"organization_id": org}, headers=ACTOR),
            422, "no owner organization",
        )  # fmt: skip
        # A cancelled upload changes nothing.
        rid = run_id(await upload(api, "class,name\nserver,cancelled-1\n"))
        assert ok(await api("POST", f"/sync-runs/cancel?run_id={rid}", headers=ACTOR))["state"] == "cancelled"
        assert scalar(database, "select count(*) from recon.source_record") == 0
        assert scalar(database, "select count(*) from recon.run_record") == 0

    run(open_mode(database), scenario)


def test_the_run_mapping_table_has_row_level_security_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        guarded = conn.execute(
            b"select c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'recon' and c.relname = 'run_mapping'"
        ).fetchone()
        assert guarded == (True,)
        policies = {r[0] for r in conn.execute(b"select tablename from pg_policies where schemaname = 'recon'")}
        assert "run_mapping" in policies
        assert conn.execute(
            b"select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'recon' and p.prosecdef"
        ).fetchone() == (0,)
        # Fail closed: cairn_scoped without a scope reads no mapping of a run.
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from recon.run_mapping").fetchone() == (0,)


# --- Review fixes ---------------------------------------------------------------------------------------------------


def test_a_person_with_several_write_grants_must_name_the_organization_of_a_new_item(
    database: str, key: TestKey
) -> None:
    # As the CSV import (cmdb.caller_default_organization): no guess, and never the default organization.
    e = build(database)
    olga = user(key, "olga", "product-owner")  # overseer of Alpha Retail and Zeta Health: two write grants
    csv = "class,name,organization\napplication,multi-none,\napplication,multi-named,Zeta Health\n"

    async def scenario(api: Api) -> None:
        old = ok(await api("POST", "/imports/cis", body=csv, token=olga))
        assert "several organizations" in str(old["rows"])
        rid = run_id(await upload(api, csv, token=olga))
        await plan(api, database, rid, olga)
        planned = {str(v["name"]): v for v in (await items(api, rid, olga)).values()}
        assert planned["multi-none"]["action"] == "error"
        assert "several organizations" in str(planned["multi-none"]["messages"])
        assert planned["multi-named"]["action"] == "create"
        assert as_dict(planned["multi-named"]["organization"])["id"] == e.health
        assert (await approve(api, database, rid, atomic=False, token=olga))["state"] == "done"

    run(oidc(database), scenario, FakeIssuer([key]))
    assert rows(database, "select name from cmdb.ci where name like 'multi-%%'") == [("multi-named",)]


def test_a_file_sent_by_hand_never_finds_the_files_of_other_people_missing(database: str) -> None:
    # Even when an administrator gives the import by hand a stale time and a missing policy.
    async def scenario(api: Api) -> None:
        body = {"stale_after_hours": 1, "on_missing": "mark"}
        ok(await api("PATCH", "/sources/manual-import", body=body, headers=ACTOR))
        first = run_id(await upload(api, "class,name\nserver,stale-a\n"))
        await plan(api, database, first)
        sql(
            database,
            "update recon.source_record set last_seen_at = now() - interval '2 hours' where last_seen_run = %s",
            first,
        )
        second = run_id(await upload(api, "class,name\nserver,stale-b\n"))
        planned = await plan(api, database, second)
        assert as_dict(planned["counts"])["missing"] == 0
        assert set(await items(api, second)) == {f"{second}:2"}

    run(open_mode(database), scenario)
