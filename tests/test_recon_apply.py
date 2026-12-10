"""Reconciliation, step 4: the apply step (roadmap 4.1, part 3, ADR 0031, migration 0035).

After the plan, the job `recon.run` writes as the source: it creates items, adds identifiers, writes the claims of the
source and their winners, and links items by the links of the records, in batches.

- A run creates items, identifiers and relationships; history shows the origin `sync`, the actor `source:<code>` and
  the run (its uid is the request id, its id is in the reason).
- The second run of the same data writes nothing: no version, no change set.
- A value changed in the source changes the item; a field set by hand does not, and the explain data says why.
- A source without the class right, or without write access, gets refused records; the other records are applied.
- A lifecycle change the rules refuse is an error of its record, not of the run.
- A job that is stopped goes on from its last batch; nothing is written twice.
- An item is never moved to another organization without an owner rule `move`.
- The first run of a source waits for an administrator; approve and cancel.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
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
from cairn.recon import store
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import (
    allow_create,
    get_run,
    items,
    machine,
    new_org,
    ok,
    process,
    rec,
    refused,
    scalar,
    send,
    user,
)
from test_tenancy_rls import build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon apply test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-apply-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_apply_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


def counts(url: str) -> dict[str, object]:
    """How many rows the writes of a run would add to: change sets, versions, identifiers, relationships, claims."""
    found = {
        table: scalar(url, f"select count(*) from {table}")  # noqa: S608 (constant table names)
        for table in (
            "cmdb.ci_history",
            "cmdb.ci_identifier",
            "cmdb.ci_rel_history",
            "recon.ci_attr_claim",
            "recon.rel_claim",
            "recon.run_change_set",
        )
    }
    # The calls of the push API have change sets of their own (origin api): only those of syncs count.
    found["sync change sets"] = scalar(url, "select count(*) from cmdb.change_set where origin = 'sync'")
    return found


def ci_named(url: str, name: str) -> str:
    return str(scalar(url, "select id from cmdb.ci where name = %s and deleted_at is null", name))


def host(key: str, name: str, serial: str, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {"class": "server", "name": name, "lifecycle": "active",
                                  "identifiers": {"serial_number": serial}, **extra}  # fmt: skip
    return rec(key, payload, "host")


def vm(key: str, name: str, uuid: str, cpu: int, *links: dict[str, object]) -> dict[str, object]:
    payload = {"class": "virtual_machine", "name": name, "lifecycle": "active",
               "identifiers": {"smbios_uuid": uuid}, "attrs": {"cpu_count": cpu}}  # fmt: skip
    return {**rec(key, payload, "vm"), "links": list(links)}


def runs_on(key: str) -> dict[str, object]:
    return {"rel_type": "runs_on", "to": key, "to_type": "host"}


async def new_source(api: Api, org: str, code: str = "vc", token: str | None = None, **more: object) -> None:
    body = {"code": code, "label": code.upper(), "kind": "push", "organization_id": org, **more}
    ok(await api("POST", "/sources", body=body, headers=None if token else ACTOR, token=token), 201)


async def approve(api: Api, rid: int, token: str | None = None) -> dict[str, object]:
    return ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=None if token else ACTOR, token=token))


async def first_run(api: Api, url: str, records: list[dict[str, object]], code: str = "vc") -> int:
    """Send the first run of a source: it waits for a person; approve it and apply it."""
    rid = await send(api, code, records)
    await process(url)
    waiting = await get_run(api, rid)
    assert waiting["state"] == "planned" and "first run" in str(waiting["stop_reason"])
    approved = await approve(api, rid)
    assert approved["state"] == "loaded" and approved["approved_by"] == "ada"
    await process(url)
    done = await get_run(api, rid)
    assert done["state"] == "done", done
    return rid


# --- AC1: items, identifiers and relationships, written as the source ---------------------------------------------


def test_ac1_a_run_creates_items_identifiers_and_relationships_with_origin_sync(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        await allow_create(api, "vc", "host", "vm")
        rid = await first_run(
            api,
            database,
            [host("h1", "esx-1", "SN-1"), host("h2", "esx-2", "SN-2"), vm("v1", "vm-1", "U-1", 4, runs_on("h1"))],
        )
        run_ = await get_run(api, rid)
        n = as_dict(run_["counts"])
        assert n["created"] == 3 and n["failed"] == 0 and n["updated"] == 0
        progress = as_dict(run_["progress"])
        assert progress["done"] == progress["total"] and progress["total"] >= 2
        plan = await items(api, rid)
        assert {k: v["result"] for k, v in plan.items()} == {"h1": "created", "h2": "created", "v1": "created"}

        esx, vm1 = ci_named(database, "esx-1"), ci_named(database, "vm-1")
        assert scalar(database, "select org_id::text from cmdb.ci where id = %s", esx) == it
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", vm1) == "4"
        # Identifiers, with the code of the source.
        assert rows(database, "select kind, value, source from cmdb.ci_identifier where ci_id = %s", vm1) == [
            ("smbios_uuid", "U-1", "vc")
        ]
        # The relationship, and the claim of the source on it.
        rel = scalar(
            database,
            "select r.id from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
            "where t.code = 'runs_on' and r.source_ci_id = %s and r.target_ci_id = %s and r.deleted_at is null",
            vm1,
            esx,
        )
        assert scalar(database, "select count(*) from recon.rel_claim where rel_id = %s", rel) == 1
        # History: origin sync, actor source:vc, the run's uid as request id and its id in the reason.
        made = rows(
            database,
            "select distinct c.origin, c.actor, c.request_id::text, c.reason from cmdb.ci_history h "
            "join cmdb.change_set c on c.id = h.change_set_id where h.ci_id in (%s, %s)",
            esx,
            vm1,
        )
        assert made == [("sync", "source:vc", run_["uid"], f"Sync run {rid}")]
        rel_made = rows(
            database,
            "select distinct c.origin, c.actor from cmdb.ci_rel_history h "
            "join cmdb.change_set c on c.id = h.change_set_id where h.rel_id = %s",
            rel,
        )
        assert rel_made == [("sync", "source:vc")]
        # Every change set of the run is kept with it.
        kept = scalar(
            database,
            "select count(*) from recon.run_change_set x join cmdb.change_set c on c.id = x.change_set_id "
            "where x.run_id = %s and c.actor = 'source:vc'",
            rid,
        )
        assert isinstance(kept, int) and kept >= 2
        # The source claims the fields its records give; no manual claim (a sync writes none).
        claims = dict(rows(database, "select attr, value from recon.ci_attr_claim where ci_id = %s", vm1))
        assert claims == {"name": "vm-1", "lifecycle": "active", "attr:cpu_count": 4}
        # The records are linked to their new items.
        assert scalar(database, "select ci_id::text from recon.source_record where external_key = 'v1'") == vm1
        # The job result holds numbers only.
        result = as_dict(
            scalar(database, "select result from jobs.job where kind = 'recon.run' order by id desc limit 1")
        )
        assert result["state"] == "done" and as_dict(result["counts"])["created"] == 3

    run(open_mode(database), scenario)


# --- AC2 and AC3: the same data again; a change in the source; a field set by hand -------------------------------


def test_ac2_ac3_the_same_data_writes_nothing_a_change_is_applied_and_a_field_set_by_hand_is_kept(
    database: str,
) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        await allow_create(api, "vc", "host", "vm")
        records = [host("h1", "esx-1", "SN-1"), vm("v1", "vm-1", "U-1", 4, runs_on("h1"))]
        await first_run(api, database, records)
        vm1 = ci_named(database, "vm-1")

        # AC2: the same data again is applied at once (the source is approved) and writes nothing.
        before = counts(database)
        versions = scalar(database, "select row_version from cmdb.ci where id = %s", vm1)
        rid2 = await send(api, "vc", records)
        await process(database)
        again = await get_run(api, rid2)
        assert again["state"] == "done" and as_dict(again["counts"])["processed"] == 0
        assert counts(database) == before
        assert scalar(database, "select row_version from cmdb.ci where id = %s", vm1) == versions

        # A person sets the CPU count by hand: a manual claim, the lock.
        ok(await api("PATCH", f"/cis/{vm1}", body={"attrs": {"cpu_count": 2}}, headers={**ACTOR, "X-Actor": "olga"}))

        # AC3: the source renames the host and gives another CPU count.
        rid3 = await send(api, "vc", [host("h1", "esx-1b", "SN-1"), vm("v1", "vm-1", "U-1", 8, runs_on("h1"))])
        await process(database)
        done = await get_run(api, rid3)
        assert done["state"] == "done"
        plan = await items(api, rid3)
        assert plan["h1"]["result"] == "updated"
        assert scalar(database, "select name from cmdb.ci where id = %s", ci_named(database, "esx-1b")) == "esx-1b"
        # The CPU count stays as set by hand; the record says why.
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", vm1) == "2"
        assert plan["v1"]["result"] == "unchanged"
        assert "CPU count (set by hand)" in str(plan["v1"]["note"])
        # The explain data: the manual claim wins, the claim of the source lost, and why.
        sources = ok(await api("GET", f"/cis/{vm1}/sources"))
        cpu = next(as_dict(f) for f in sources["fields"] if as_dict(f)["field"] == "attr:cpu_count")
        assert as_dict(cpu["winner"])["source"] == "manual"
        lost = next(as_dict(c) for c in cpu["claims"] if as_dict(c)["source"] == "vc")
        assert lost["value"] == 8 and lost["wins"] is False and "priority 100 against 0" in str(lost["why"])
        # The new version of the host is a sync of this run.
        origin = rows(
            database,
            "select c.origin, c.request_id::text from cmdb.ci_history h "
            "join cmdb.change_set c on c.id = h.change_set_id where h.ci_id = %s order by h.row_version desc limit 1",
            ci_named(database, "esx-1b"),
        )
        assert origin == [("sync", done["uid"])]

    run(open_mode(database), scenario)


# --- Relationships follow the records -------------------------------------------------------------------------------


def test_relationships_follow_the_records_and_one_made_by_a_person_is_never_deleted(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        await allow_create(api, "vc", "host", "vm")
        await first_run(
            api,
            database,
            [host("h1", "esx-1", "SN-1"), host("h2", "esx-2", "SN-2"), vm("v1", "vm-1", "U-1", 4, runs_on("h1")),
             vm("v2", "vm-2", "U-2", 4)],
        )  # fmt: skip
        h1, h2, v1, v2 = (ci_named(database, n) for n in ("esx-1", "esx-2", "vm-1", "vm-2"))
        # A person links vm-2 to esx-1 by hand.
        body = {"rel_type": "runs_on", "source_id": v2, "target_id": h1}
        by_hand = str(ok(await api("POST", "/relationships", body=body, headers=ACTOR), 201)["id"])

        # vm-1 moves to esx-2; vm-2 now names esx-1 too (the source claims the relationship of the person); a link
        # to a key the source does not have is a message of its record.
        await send(
            api,
            "vc",
            [host("h1", "esx-1", "SN-1"), host("h2", "esx-2", "SN-2"), vm("v1", "vm-1", "U-1", 4, runs_on("h2")),
             vm("v2", "vm-2", "U-2", 4, runs_on("h1")),
             vm("v3", "vm-3", "U-3", 4, {"rel_type": "runs_on", "to": "nowhere"})],
        )  # fmt: skip
        await process(database)

        def live(source: str) -> list[tuple[object, ...]]:
            return rows(
                database,
                "select target_ci_id::text from cmdb.ci_rel where source_ci_id = %s and deleted_at is null",
                source,
            )

        assert live(v1) == [(h2,)]
        assert scalar(database, "select count(*) from recon.rel_claim where rel_id = %s", by_hand) == 1
        assert live(v2) == [(h1,)]
        v3 = scalar(database, "select status || ': ' || message from recon.source_record where external_key = 'v3'")
        assert str(v3).startswith("error") and "no item is found for the link runs_on to nowhere" in str(v3)
        assert live(ci_named(database, "vm-3")) == []

        # vm-2 drops its link: the claim goes, the relationship made by the person stays.
        await send(
            api,
            "vc",
            [host("h1", "esx-1", "SN-1"), host("h2", "esx-2", "SN-2"), vm("v1", "vm-1", "U-1", 4, runs_on("h2")),
             vm("v2", "vm-2", "U-2", 4), vm("v3", "vm-3", "U-3", 4)],
        )  # fmt: skip
        await process(database)
        assert live(v2) == [(h1,)]
        assert scalar(database, "select count(*) from recon.rel_claim where rel_id = %s", by_hand) == 0
        # The relationship of vm-1 to esx-1 that the sync made, and nobody claims, was deleted.
        assert (
            scalar(
                database,
                "select count(*) from cmdb.ci_rel "
                "where source_ci_id = %s and target_ci_id = %s and deleted_at is not null",
                v1,
                h1,
            )
            == 1
        )

    run(open_mode(database), scenario)


# --- AC4: rights and tenancy ----------------------------------------------------------------------------------------


def test_ac4_refused_records_are_errors_and_the_others_are_applied(database: str, key: TestKey) -> None:
    e = build(database)
    admin = user(key, "ada", "admin")
    feeder = machine(key, "retail-feeder", "importer")
    zelda = user(key, "zelda", "importer")
    with psycopg.connect(database) as conn:
        # The importer may not create business services (a refused class right).
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(
            b"insert into rights.class_right (role, class_id, action, allowed) "
            b"select 'importer', id, 'create', false from cmdb.ci_class where code = 'business_service'"
        )

    async def scenario(api: Api) -> None:
        grant = {"subject": "sub-retail-feeder", "organization_id": e.retail, "level": "write"}
        ok(await api("POST", "/grants", token=admin, headers=ACTOR, body=grant), 201)
        await new_source(api, e.retail, "alpha-src", token=admin, subject="sub-retail-feeder")
        await allow_create(api, "alpha-src", "app", token=admin)
        before = scalar(database, "select count(*) from cmdb.ci")
        rid = await send(
            api,
            "alpha-src",
            [rec("ok", {"class": "application", "name": "alpha-new-app"}, "app"),
             rec("unit-b", {"class": "application", "name": "zeta-new-app", "organization": "Zeta Health"}, "app"),
             rec("no-right", {"class": "business_service", "name": "alpha-new-service"}, "app")],
            token=feeder,
        )  # fmt: skip
        await process(database)
        # The first run of a source: only an administrator approves it.
        refused(await api("POST", f"/sync-runs/approve?run_id={rid}", token=feeder), 403, "administrator")
        refused(await api("POST", f"/sync-runs/cancel?run_id={rid}", token=zelda), 404)
        await approve(api, rid, admin)
        await process(database)
        done = await get_run(api, rid, admin)
        assert done["state"] == "done"
        plan = await items(api, rid, admin)
        assert plan["ok"]["result"] == "created"
        assert plan["unit-b"]["action"] == "error" and plan["unit-b"]["result"] is None
        assert plan["no-right"]["action"] == "error" and "creating" in str(plan["no-right"]["messages"])
        assert scalar(database, "select count(*) from cmdb.ci") == before + 1
        assert scalar(database, "select org_id::text from cmdb.ci where name = 'alpha-new-app'") == e.retail
        for name in ("zeta-new-app", "alpha-new-service"):
            assert scalar(database, "select count(*) from cmdb.ci where name = %s", name) == 0
        # The source is approved now: its next run is applied by itself, as the source (write scope).
        rid2 = await send(
            api, "alpha-src", [rec("ok", {"class": "application", "name": "alpha-new-app", "lifecycle": "active"},
                                   "app")], token=feeder
        )  # fmt: skip
        await process(database)
        assert (await get_run(api, rid2, feeder))["state"] == "done"
        assert scalar(database, "select lifecycle from cmdb.ci where name = 'alpha-new-app'") == "active"
        made = rows(
            database,
            "select distinct c.actor, c.actor_subject, c.origin from cmdb.ci_history h "
            "join cmdb.change_set c on c.id = h.change_set_id join cmdb.ci i on i.id = h.ci_id "
            "where i.name = 'alpha-new-app'",
        )
        assert made == [("source:alpha-src", "sub-retail-feeder", "sync")]
        # A unit user of another unit reads nothing of these runs.
        refused(await api("GET", f"/sync-runs/items?run_id={rid}", token=zelda), 404)
        text = json.dumps((await api("GET", "/sync-runs", token=zelda)).body)
        assert "alpha-src" not in text

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC5: a lifecycle change the rules refuse -------------------------------------------------------------------------


def test_ac5_a_lifecycle_change_the_rules_refuse_is_an_error_of_the_record(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        await allow_create(api, "vc", "host")
        await first_run(api, database, [host("h1", "esx-1", "SN-1"), host("h2", "esx-2", "SN-2")])
        rules = {"transitions": [{"from": "active", "to": "retired"}, {"from": "planned", "to": "active"}]}
        ok(await api("PUT", "/lifecycle-transitions/server", body=rules, headers=ACTOR))

        rid = await send(
            api,
            "vc",
            [host("h1", "esx-1", "SN-1", lifecycle="planned"), host("h2", "esx-2-renamed", "SN-2")],
        )
        await process(database)
        done = await get_run(api, rid)
        assert done["state"] == "done"
        assert as_dict(done["counts"])["failed"] == 1 and as_dict(done["counts"])["updated"] == 1
        plan = await items(api, rid)
        assert plan["h1"]["result"] == "error"
        assert "the lifecycle cannot go from Active to Planned" in str(plan["h1"]["messages"])
        assert plan["h2"]["result"] == "updated"
        assert scalar(database, "select lifecycle from cmdb.ci where name = 'esx-1'") == "active"
        assert scalar(database, "select count(*) from cmdb.ci where name = 'esx-2-renamed'") == 1
        status = scalar(database, "select status from recon.source_record where external_key = 'h1'")
        assert status == "error"
        # The claim of the source on the lifecycle was not written either.
        h1 = ci_named(database, "esx-1")
        assert (
            scalar(
                database,
                "select value #>> '{}' from recon.ci_attr_claim where ci_id = %s and attr = 'lifecycle'",
                h1,
            )
            == "active"
        )

    run(open_mode(database), scenario)


# --- AC6: a job that is stopped goes on from its last batch -------------------------------------------------------

# Batch 2 kills the database session of the worker, as a stopped pod would.
_KILL_AT_2 = """
select case when %(batch)s::int = 2 and pg_terminate_backend(pg_backend_pid()) then null::jsonb
            else recon.apply_batch(%(run)s::bigint, %(batch)s::int, %(one_by_one)s::boolean) end
"""


def test_ac6_a_killed_job_goes_on_from_its_last_batch_and_writes_nothing_twice(
    database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        await allow_create(api, "vc", "host")
        records = [host(f"h{n}", f"esx-{n}", f"SN-{n}") for n in range(1, 5)]
        rid = await send(api, "vc", records)
        await process(database)
        await approve(api, rid)
        with psycopg.connect(database) as conn:
            conn.execute(
                b"update jobs.job set payload = payload || '{\"batch_size\": 1}' "
                b"where kind = 'recon.run' and state = 'queued'"
            )
        with monkeypatch.context() as m:
            m.setattr(store, "APPLY_BATCH", _KILL_AT_2)
            await process(database)
        stopped = await get_run(api, rid)
        assert stopped["state"] == "applying"
        assert as_dict(stopped["progress"]) == {"done": 1, "total": 4}
        assert stopped["heartbeat_at"] is not None
        assert scalar(database, "select count(*) from cmdb.ci where name like 'esx-%%'") == 1
        # The job is tried again (here: at once).
        with psycopg.connect(database) as conn:
            conn.execute(b"update jobs.job set run_after = now() where kind = 'recon.run' and state = 'queued'")
        await process(database)
        done = await get_run(api, rid)
        assert done["state"] == "done" and as_dict(done["progress"]) == {"done": 4, "total": 4}
        assert as_dict(done["counts"])["created"] == 4
        # Each item once, with one version; one change set per batch.
        assert scalar(database, "select count(*) from cmdb.ci where name like 'esx-%%'") == 4
        assert rows(database, "select count(*), max(row_version) from cmdb.ci where name like 'esx-%%'") == [(4, 1)]
        assert scalar(database, "select count(*) from recon.run_change_set where run_id = %s", rid) == 4
        # A batch already applied is skipped.
        with psycopg.connect(database) as conn:
            again = conn.execute(b"select recon.apply_batch(%s, 1, false)", (rid,)).fetchone()
        assert again is not None and as_dict(again[0])["state"] == "done"

    run(open_mode(database), scenario)


def test_one_run_applies_at_a_time(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it, "one")
        await new_source(api, it, "two")
        await allow_create(api, "one", "host")
        await allow_create(api, "two", "host")
        await first_run(api, database, [host("a", "esx-a", "SN-A")], "one")
        await first_run(api, database, [host("b", "esx-b", "SN-B")], "two")
        # Run one is applying (its job is still writing): run two waits, without matching, and is planned later.
        r1 = await send(api, "one", [host("a", "esx-a2", "SN-A")])
        with psycopg.connect(database) as conn:
            conn.execute(b"update recon.run set state = 'applying', batches = '{\"write\": 1}' where id = %s", (r1,))
            conn.execute(
                b"update jobs.job set state = 'running', locked_by = 'other-worker', heartbeat_at = now() "
                b"where state = 'queued'"
            )
        r2 = await send(api, "two", [host("b", "esx-b2", "SN-B")])
        await process(database)
        assert (await get_run(api, r2))["state"] == "loaded"
        assert (await get_run(api, r1))["state"] == "applying"
        assert scalar(database, "select count(*) from cmdb.ci where name = 'esx-b2'") == 0
        waiting = scalar(
            database,
            "select count(*) from jobs.job where kind = 'recon.run' and state = 'queued' and run_after > now()",
        )
        assert waiting == 1

    run(open_mode(database), scenario)


# --- AC7: never move an item without a `move` rule ---------------------------------------------------------------


def test_ac7_an_item_moves_to_another_organization_only_with_a_move_rule(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        retail = await new_org(api, "Retail")
        health = await new_org(api, "Health")
        await new_source(api, it)
        await allow_create(api, "vc", "host")
        await first_run(api, database, [host("h1", "esx-1", "SN-1", organization="Retail")])
        h1 = ci_named(database, "esx-1")
        assert scalar(database, "select org_id::text from cmdb.ci where id = %s", h1) == retail

        # The record names another organization: the item keeps its owner (no rule), and the record says so.
        rid = await send(api, "vc", [host("h1", "esx-1", "SN-1", organization="Health", attrs={"cpu_count": 8})])
        await process(database)
        assert (await get_run(api, rid))["state"] == "done"
        assert scalar(database, "select org_id::text from cmdb.ci where id = %s", h1) == retail
        assert "keeps its owner" in str((await items(api, rid))["h1"]["note"])
        assert scalar(database, "select count(*) from recon.ci_attr_claim where attr = 'organization'") == 0

        # An owner rule `move`: the source claims the owner, and the item moves.
        rules = {"rules": [{"from_field": "organization", "match": "org_path", "on_existing": "move"}]}
        ok(await api("PUT", "/sources/vc/owner-rules", body=rules, headers=ACTOR))
        rid2 = await send(api, "vc", [host("h1", "esx-1", "SN-1", organization="Health", attrs={"cpu_count": 16})])
        await process(database)
        assert (await get_run(api, rid2))["state"] == "done"
        assert scalar(database, "select org_id::text from cmdb.ci where id = %s", h1) == health

    run(open_mode(database), scenario)


# --- Approve and cancel ---------------------------------------------------------------------------------------------


def test_a_waiting_run_is_cancelled_and_only_a_planned_run_is_approved(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        await allow_create(api, "vc", "host")
        rid = await send(api, "vc", [host("h1", "esx-1", "SN-1")])
        await process(database)
        cancelled = ok(await api("POST", f"/sync-runs/cancel?run_id={rid}", headers=ACTOR))
        assert cancelled["state"] == "cancelled" and "ada" in str(cancelled["message"])
        refused(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR), 422, "planned")
        refused(await api("POST", f"/sync-runs/cancel?run_id={rid}", headers=ACTOR), 422)
        refused(await api("POST", "/sync-runs/approve?run_id=999999", headers=ACTOR), 404)
        assert scalar(database, "select count(*) from cmdb.ci where name = 'esx-1'") == 0
        # The source is not approved by a cancel: its next run waits too.
        rid2 = await send(api, "vc", [host("h1", "esx-1", "SN-1")])
        await process(database)
        assert (await get_run(api, rid2))["state"] == "planned"
        # In mode review, an approved source waits too.
        await approve(api, rid2)
        await process(database)
        rid3 = await send(api, "vc", [host("h1", "esx-1", "SN-1", attrs={"cpu_count": 2})], mode="review")
        await process(database)
        waiting = await get_run(api, rid3)
        assert waiting["state"] == "planned" and "review" in str(waiting["stop_reason"])
        await approve(api, rid3)
        await process(database)
        assert (await get_run(api, rid3))["state"] == "done"
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where name = 'esx-1'") == "2"
        # The approval of the first run is in the history of the source.
        history = await api("GET", "/sources/vc/history", headers=ACTOR)
        assert history.status == 200 and "first_run_approved" in json.dumps(history.body)

    run(open_mode(database), scenario)


def test_new_tables_have_policies_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        tables = dict(
            conn.execute(
                b"select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                b"where n.nspname = 'recon' and c.relkind in ('r', 'p')"
            ).fetchall()
        )
        assert {"run_change_set", "run_seen"} <= set(tables)
        assert all(tables.values()), tables
        policies = {r[0] for r in conn.execute(b"select tablename from pg_policies where schemaname = 'recon'")}
        assert {"run_change_set", "run_seen", "rel_claim"} <= policies
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'recon' and p.prosecdef"
        ).fetchall()
        assert definers == []


def test_the_job_payload_is_checked() -> None:
    from cairn.recon import jobs

    with pytest.raises(ValueError, match="batch_size"):
        jobs._batch_size({"batch_size": 0})  # noqa: SLF001 (the check of the payload)
    assert jobs._batch_size({}) == 1000  # noqa: SLF001
