"""Reconciliation, step 6: missing and stale records, and the safety stop (roadmap 4.3, ADR 0032, migration 0037).

- A record missing from one full run changes nothing; after the grace it follows the policy of the source (mark,
  retire, delete; nothing).
- A partial run never marks anything missing.
- An item another source still sees, or that a person made, only loses the claims of the source; the winners are
  computed again.
- 11% missing with a limit of 10%: the run waits for a person and nothing is written; approved, it is planned again
  and applied without the stop.
- A run with zero records waits; too few records against the last full run, too many creates or updates, wait too.
- A source with no run for a week retires nothing: a daily check only notes "no successful run since".
- An item the sync deleted and seen again is restored; one a person deleted goes to the review queue.
- A stale record (a source that never sends a full list) counts as missing inside a run of that source.
- A daily run that changes nothing leaves no change set of a sync.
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
from test_recon_apply import ACTOR, approve, ci_named, counts, host, new_source, rows
from test_recon_match import allow_create, get_run, items, machine, new_ci, ok, process, refused, scalar, send, user


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-missing-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_missing_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def sql(url: str, *statements: str) -> None:
    """Run set-up statements in one transaction, with a change set."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        for statement in statements:
            conn.execute(statement.encode())


def hosts(n: int, *, skip: tuple[int, ...] = ()) -> list[dict[str, object]]:
    return [host(f"h{i}", f"esx-{i}", f"SN-{i}") for i in range(1, n + 1) if i not in skip]


async def org(api: Api, name: str = "IT") -> str:
    return str(ok(await api("POST", "/organizations", body={"name": name}, headers=ACTOR), 201)["id"])


async def setup(api: Api, url: str, n: int, **source: object) -> int:
    """A source `vc` (full runs) whose first run, of `n` hosts, is approved and applied. Returns the run id."""
    await new_source(api, await org(api), **source)
    await allow_create(api, "vc", "host")
    rid = await send(api, "vc", hosts(n), full=True)
    await process(url)
    waiting = await get_run(api, rid)
    assert waiting["state"] == "planned" and "first run" in str(waiting["stop_reason"])
    await approve(api, rid)
    await process(url)
    assert (await get_run(api, rid))["state"] == "done"
    return rid


async def full_run(api: Api, url: str, records: list[dict[str, object]], **body: object) -> dict[str, object]:
    rid = await send(api, "vc", records, full=True, **body)
    await process(url)
    return await get_run(api, rid)


def record(url: str, key: str) -> tuple[object, ...]:
    """Status, missing_runs and whether the record's claims were dropped, of record `key` of source vc."""
    found = rows(
        url,
        "select x.status, x.missing_runs, x.dropped_run is not null from recon.source_record x "
        "join recon.source s on s.id = x.source_id where s.code = 'vc' and x.external_key = %s",
        key,
    )
    return found[0]


def claims_of(url: str, ci: str, source: str = "vc") -> int:
    return int(
        str(
            scalar(
                url,
                "select count(*) from recon.ci_attr_claim x join recon.source s on s.id = x.source_id "
                "where x.ci_id = %s and s.code = %s",
                ci,
                source,
            )
        )
    )


def lifecycle(url: str, ci: str) -> object:
    return scalar(url, "select lifecycle from cmdb.ci where id = %s", ci)


# --- AC1: the grace, then the policy ----------------------------------------------------------------------------------


def test_ac1_a_record_missing_from_one_full_run_changes_nothing_then_the_policy_retires_it(database: str) -> None:
    async def scenario(api: Api) -> None:
        await setup(api, database, 3, on_missing="retire", stop_missing_pct=None)
        esx3 = ci_named(database, "esx-3")
        before = claims_of(database, esx3)
        assert before > 0

        # One full run without h3: only the counter moves.
        second = await full_run(api, database, hosts(3, skip=(3,)))
        assert second["state"] == "done", second
        assert as_dict(second["counts"])["missing"] == 1 and as_dict(second["counts"])["retire"] == 0
        plan = await items(api, int(str(second["id"])))
        assert plan["h3"]["action"] == "missing" and "1 of 2 full runs" in str(plan["h3"]["note"])
        assert record(database, "h3") == ("matched", 1, False)
        assert lifecycle(database, esx3) == "active" and claims_of(database, esx3) == before

        # The second full run without it: the grace is over, the item is retired as the source (origin sync).
        third = await full_run(api, database, hosts(3, skip=(3,)))
        assert third["state"] == "done", third
        assert as_dict(third["counts"])["retire"] == 1 and as_dict(third["counts"])["retired"] == 1
        plan = await items(api, int(str(third["id"])))
        assert plan["h3"]["action"] == "retire" and plan["h3"]["result"] == "retired"
        assert lifecycle(database, esx3) == "retired"
        assert claims_of(database, esx3) == 0
        assert record(database, "h3") == ("gone", 2, True)
        made = rows(
            database,
            "select c.origin, c.actor from cmdb.ci_history h join cmdb.change_set c on c.id = h.change_set_id "
            "where h.ci_id = %s order by h.row_version desc limit 1",
            esx3,
        )
        assert made == [("sync", "source:vc")]
        # The other items did not change; the next full run without h3 does nothing more to it.
        assert lifecycle(database, ci_named(database, "esx-1")) == "active"
        fourth = await full_run(api, database, hosts(3, skip=(3,)))
        assert fourth["state"] == "done" and as_dict(fourth["counts"])["missing"] == 0
        # The page of the item: the record of the source is gone, with when it was last seen.
        panel = ok(await api("GET", f"/cis/{esx3}/sources"))
        assert [as_dict(r)["status"] for r in panel["records"]] == ["gone"]  # type: ignore[union-attr]

    run(open_mode(database), scenario)


def test_ac1_the_policies_mark_delete_and_nothing(database: str) -> None:
    sql(
        database,
        "insert into rights.class_right (role, class_id, action, allowed) "
        "select 'importer', id, 'delete', true from cmdb.ci_class where code = 'ci'",
    )

    async def scenario(api: Api) -> None:
        await setup(api, database, 4, on_missing="mark", missing_grace_runs=1, stop_missing_pct=None)
        esx = {i: ci_named(database, f"esx-{i}") for i in (1, 2, 3, 4)}

        # mark: the record is gone, the item keeps its values and its lifecycle.
        await full_run(api, database, hosts(4, skip=(4,)))
        assert record(database, "h4") == ("gone", 1, True)
        assert lifecycle(database, esx[4]) == "active" and claims_of(database, esx[4]) == 0
        assert scalar(database, "select deleted_at is null from cmdb.ci where id = %s", esx[4]) is True

        # delete: a soft delete, as the source.
        ok(await api("PATCH", "/sources/vc", body={"on_missing": "delete"}, headers=ACTOR))
        gone = await full_run(api, database, hosts(4, skip=(3, 4)))
        assert gone["state"] == "done" and as_dict(gone["counts"])["deleted"] == 1
        assert scalar(database, "select deleted_at is not null from cmdb.ci where id = %s", esx[3]) is True
        assert record(database, "h3") == ("gone", 1, True)

        # nothing: the item stays as it is, the record keeps its status; only the claims of the source go.
        ok(await api("PATCH", "/sources/vc", body={"on_missing": "nothing"}, headers=ACTOR))
        kept = await full_run(api, database, hosts(4, skip=(2, 3, 4)))
        assert kept["state"] == "done"
        assert record(database, "h2") == ("matched", 1, True)
        assert lifecycle(database, esx[2]) == "active" and claims_of(database, esx[2]) == 0
        assert scalar(database, "select deleted_at is null from cmdb.ci where id = %s", esx[2]) is True

        # Seen again: the claims come back (and the item the sync deleted is live again).
        back = await full_run(api, database, hosts(4))
        assert back["state"] == "done", back
        for i in (2, 3, 4):
            assert claims_of(database, esx[i]) > 0, i
            assert record(database, f"h{i}") == ("matched", 0, False), i
        assert scalar(database, "select deleted_at is null from cmdb.ci where id = %s", esx[3]) is True

    run(open_mode(database), scenario)


def test_ac1_retire_and_delete_need_the_rights_of_the_source(database: str) -> None:
    async def scenario(api: Api) -> None:
        # The importer has no right to delete items: the plan says so, and nothing is deleted.
        await setup(api, database, 2, on_missing="delete", missing_grace_runs=1, stop_missing_pct=None)
        esx2 = ci_named(database, "esx-2")
        refused_run = await full_run(api, database, hosts(2, skip=(2,)))
        assert refused_run["state"] == "done"
        plan = await items(api, int(str(refused_run["id"])))
        assert plan["h2"]["action"] == "error" and "deleting" in str(plan["h2"]["messages"])
        assert scalar(database, "select deleted_at is null from cmdb.ci where id = %s", esx2) is True
        assert claims_of(database, esx2) > 0
        # It is tried again by the next full run.
        assert record(database, "h2") == ("matched", 1, False)

    run(open_mode(database), scenario)


# --- AC2: a partial run never marks anything missing ------------------------------------------------------------------


def test_ac2_a_partial_run_never_marks_anything_missing(database: str) -> None:
    async def scenario(api: Api) -> None:
        await setup(api, database, 3, on_missing="retire", missing_grace_runs=1, stop_missing_pct=None)
        esx3 = ci_named(database, "esx-3")
        claimed = claims_of(database, esx3)
        for _ in range(3):
            partial = await send(api, "vc", hosts(3, skip=(3,)))
            await process(database)
            done = await get_run(api, partial)
            assert done["state"] == "done" and as_dict(done["counts"])["missing"] == 0
        assert record(database, "h3") == ("matched", 0, False)
        assert lifecycle(database, esx3) == "active" and claims_of(database, esx3) == claimed
        # A full run of another record type does not miss the hosts either.
        other = await full_run(api, database, hosts(2), record_types=["vm"])
        assert other["state"] == "done" and as_dict(other["counts"])["missing"] == 0
        assert record(database, "h3") == ("matched", 0, False)

    run(open_mode(database), scenario)


# --- AC3: an item another source still sees, or that a person made, only loses claims ---------------------------------


def test_ac3_an_item_another_source_sees_or_a_person_made_only_loses_the_claims(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await org(api)
        await new_source(api, it, on_missing="retire", missing_grace_runs=1, stop_missing_pct=None, priority=10)
        await allow_create(api, "vc", "host")
        await new_source(api, it, "cmdbx")
        await allow_create(api, "cmdbx", "host")
        made = await new_ci(api, "server", "by-hand", it, serial_number="SN-9")

        records = [host("h1", "esx-1", "SN-1", attrs={"cpu_count": 8}), host("h9", "by-hand", "SN-9")]
        rid = await send(api, "vc", records, full=True)
        await process(database)
        await approve(api, rid)
        await process(database)
        esx1 = ci_named(database, "esx-1")
        # The other source sees esx-1 too, with another CPU count; vc ranks before it and wins.
        other = await send(api, "cmdbx", [host("x1", "esx-1", "SN-1", attrs={"cpu_count": 4})])
        await process(database)
        await approve(api, other)
        await process(database)
        assert (await get_run(api, other))["state"] == "done"
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", esx1) == "8"

        gone = await full_run(api, database, [host("h0", "esx-0", "SN-0")])
        assert gone["state"] == "done", gone
        plan = await items(api, int(str(gone["id"])))
        assert plan["h1"]["action"] == "missing" and "another source still sees it" in str(plan["h1"]["note"])
        assert plan["h9"]["action"] == "missing"
        # esx-1: the claims of vc go, the claim of the other source wins now; the item is not retired.
        assert claims_of(database, esx1) == 0 and claims_of(database, esx1, "cmdbx") > 0
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", esx1) == "4"
        assert lifecycle(database, esx1) == "active"
        # The item a person made: not retired either.
        assert lifecycle(database, made) == "active" and claims_of(database, made) == 0
        assert record(database, "h1") == ("gone", 1, True)

    run(open_mode(database), scenario)


# --- AC4: the safety stop ---------------------------------------------------------------------------------------------


def test_ac4_eleven_percent_missing_with_a_limit_of_ten_waits_and_writes_nothing(database: str) -> None:
    async def scenario(api: Api) -> None:
        await setup(api, database, 9, on_missing="retire", missing_grace_runs=1)
        before = counts(database)
        esx9 = ci_named(database, "esx-9")

        held = await full_run(api, database, hosts(9, skip=(9,)))
        assert held["state"] == "planned", held
        assert "1 of 9 records are missing, more than 10%" in str(held["stop_reason"])
        assert as_dict(held["counts"])["retire"] == 1
        # Nothing is written: no version, no claim removed, no counter moved.
        assert counts(database) == before
        assert lifecycle(database, esx9) == "active"
        assert record(database, "h9") == ("matched", 0, False)

        # A person approves: the run is planned again and applied without the stop.
        approved = await approve(api, int(str(held["id"])))
        assert approved["state"] == "loaded"
        await process(database)
        done = await get_run(api, int(str(held["id"])))
        assert done["state"] == "done" and done["stop_reason"] is None
        assert lifecycle(database, esx9) == "retired"

    run(open_mode(database), scenario)


def test_ac4_ten_percent_missing_is_within_the_limit(database: str) -> None:
    async def scenario(api: Api) -> None:
        await setup(api, database, 10)
        done = await full_run(api, database, hosts(10, skip=(10,)))
        assert done["state"] == "done", done
        assert record(database, "h10") == ("matched", 1, False)

    run(open_mode(database), scenario)


def test_ac4_an_importer_with_write_access_approves_a_held_run(database: str, key: TestKey) -> None:
    admin = user(key, "ada", "admin")
    feeder = machine(key, "vc-feeder", "importer")
    olga = user(key, "olga", "importer")

    async def scenario(api: Api) -> None:
        it = ok(await api("POST", "/organizations", body={"name": "IT"}, token=admin, headers=ACTOR), 201)["id"]
        other = ok(await api("POST", "/organizations", body={"name": "Other"}, token=admin, headers=ACTOR), 201)["id"]
        for subject, where in (("sub-vc-feeder", it), ("sub-olga", it), ("sub-zed", other)):
            grant = {"subject": subject, "organization_id": where, "level": "write"}
            ok(await api("POST", "/grants", token=admin, headers=ACTOR, body=grant), 201)
        ok(await api("PUT", "/write-scope", body={"checked": True}, token=admin, headers=ACTOR))
        await new_source(api, str(it), token=admin, subject="sub-vc-feeder")
        await allow_create(api, "vc", "host", token=admin)
        first = await send(api, "vc", hosts(3), token=feeder, full=True)
        await process(database)
        await approve(api, first, admin)
        await process(database)
        held = await send(api, "vc", hosts(3, skip=(3,)), token=feeder, full=True)
        await process(database)
        assert (await get_run(api, held, admin))["state"] == "planned"
        zed = user(key, "zed", "importer")
        refused(await api("POST", f"/sync-runs/approve?run_id={held}", token=zed), 403, "write access")
        reader = user(key, "rita", "product-owner")
        refused(await api("POST", f"/sync-runs/approve?run_id={held}", token=reader), 403)
        approved = ok(await api("POST", f"/sync-runs/approve?run_id={held}", token=olga))
        assert approved["approved_by"] == "olga"
        await process(database)
        assert (await get_run(api, held, admin))["state"] == "done"

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac5_a_run_with_zero_records_waits(database: str) -> None:
    async def scenario(api: Api) -> None:
        await setup(api, database, 2, stop_missing_pct=None)
        rid = ok(await api("POST", "/sources/vc/runs", body={"full": True}, headers=ACTOR), 201)["id"]
        ok(await api("POST", f"/sources/vc/runs/{rid}/complete", body={"counts": {}}, headers=ACTOR))
        await process(database)
        held = await get_run(api, int(str(rid)))
        assert held["state"] == "planned" and "the run has no records" in str(held["stop_reason"])
        assert record(database, "h1") == ("matched", 0, False)
        # Cancelled, it leaves nothing behind.
        ok(await api("POST", f"/sync-runs/cancel?run_id={rid}", headers=ACTOR))
        assert lifecycle(database, ci_named(database, "esx-1")) == "active"

    run(open_mode(database), scenario)


def test_too_few_records_and_too_many_creates_or_updates_wait(database: str) -> None:
    async def scenario(api: Api) -> None:
        await setup(api, database, 10, stop_missing_pct=None)
        few = await full_run(api, database, hosts(4))
        assert few["state"] == "planned"
        assert "fewer than 50% of the 10 records of the last full run" in str(few["stop_reason"])
        ok(await api("POST", f"/sync-runs/cancel?run_id={few['id']}", headers=ACTOR))

        ok(await api("PATCH", "/sources/vc", body={"stop_create_pct": 10, "stop_update_pct": 20}, headers=ACTOR))
        more = hosts(10) + [host("n1", "new-1", "NEW-1"), host("n2", "new-2", "NEW-2")]
        created = await full_run(api, database, more)
        assert created["state"] == "planned"
        assert "2 items to create, more than 10% of the 10 records known before the run" in str(created["stop_reason"])
        ok(await api("POST", f"/sync-runs/cancel?run_id={created['id']}", headers=ACTOR))

        renamed = [host(f"h{i}", f"esx-{i}-b" if i <= 3 else f"esx-{i}", f"SN-{i}") for i in range(1, 11)]
        updated = await full_run(api, database, renamed)
        assert updated["state"] == "planned"
        assert "3 items to update, more than 20%" in str(updated["stop_reason"])
        assert scalar(database, "select count(*) from cmdb.ci where name like 'esx-%%-b'") == 0

    run(open_mode(database), scenario)


# --- AC6: a silent source retires nothing -----------------------------------------------------------------------------


def test_ac6_a_source_with_no_run_for_a_week_retires_nothing(database: str) -> None:
    async def scenario(api: Api) -> None:
        await setup(api, database, 3, on_missing="retire", missing_grace_runs=1, stale_after_hours=24)
        sql(database, "update recon.run set ended_at = now() - interval '8 days'")
        before = counts(database)
        sql(database, "insert into jobs.job (kind, payload, created_by) values ('recon.check_silent', '{}', 'test')")
        assert await process(database) == 1
        assert scalar(database, "select result from jobs.job order by id desc limit 1") == {"silent": 1, "cleared": 0}
        source = ok(await api("GET", "/sources/vc"))
        assert source["silent_since"] is not None
        # Nothing is retired, marked or changed.
        assert counts(database) == before
        for i in (1, 2, 3):
            assert lifecycle(database, ci_named(database, f"esx-{i}")) == "active"
            assert record(database, f"h{i}") == ("matched", 0, False)
        assert scalar(database, "select count(*) from jobs.job_schedule where kind = 'recon.check_silent'") == 1

        # A run applied again: the source is no longer silent.
        await full_run(api, database, hosts(3))
        assert ok(await api("GET", "/sources/vc"))["silent_since"] is None

    run(open_mode(database), scenario)


def test_a_stale_record_counts_as_missing_only_inside_a_run_of_its_source(database: str) -> None:
    async def scenario(api: Api) -> None:
        await new_source(api, await org(api), on_missing="retire", stale_after_hours=2, stop_missing_pct=None)
        await allow_create(api, "vc", "host")
        rid = await send(api, "vc", hosts(3))
        await process(database)
        await approve(api, rid)
        await process(database)
        sql(
            database,
            "update recon.source_record set last_seen_at = now() - interval '3 hours' where external_key = 'h3'",
        )
        # No run, no change.
        assert lifecycle(database, ci_named(database, "esx-3")) == "active"
        # A run of the source (not full) that does not send h3: it is stale, so it counts as missing at once.
        done = await send(api, "vc", hosts(2))
        await process(database)
        run_ = await get_run(api, done)
        assert run_["state"] == "done", run_
        plan = await items(api, done)
        assert "not seen for more than 2 hours" in str(plan["h3"]["note"])
        assert lifecycle(database, ci_named(database, "esx-3")) == "retired"
        assert lifecycle(database, ci_named(database, "esx-1")) == "active"

    run(open_mode(database), scenario)


# --- AC7: seen again: restored when the sync deleted it, review when a person did -------------------------------------


def test_ac7_an_item_the_sync_deleted_is_restored_and_one_a_person_deleted_goes_to_review(database: str) -> None:
    sql(
        database,
        "insert into rights.class_right (role, class_id, action, allowed) "
        "select 'importer', id, 'delete', true from cmdb.ci_class where code = 'ci'",
    )

    async def scenario(api: Api) -> None:
        await setup(api, database, 3, on_missing="delete", missing_grace_runs=1, stop_missing_pct=None)
        esx2, esx3 = ci_named(database, "esx-2"), ci_named(database, "esx-3")
        # The sync deletes esx-3 (missing); a person deletes esx-2.
        await full_run(api, database, hosts(3, skip=(3,)))
        assert scalar(database, "select deleted_at is not null from cmdb.ci where id = %s", esx3) is True
        assert (await api("DELETE", f"/cis/{esx2}", headers=ACTOR)).status == 204

        back = await full_run(api, database, hosts(3))
        assert back["state"] == "done", back
        plan = await items(api, int(str(back["id"])))
        # esx-3 is restored, as the source.
        assert plan["h3"]["action"] == "update" and plan["h3"]["result"] == "updated"
        assert scalar(database, "select deleted_at is null from cmdb.ci where id = %s", esx3) is True
        assert record(database, "h3") == ("matched", 0, False)
        restored = rows(
            database,
            "select c.origin, c.actor from cmdb.ci_history h join cmdb.change_set c on c.id = h.change_set_id "
            "where h.ci_id = %s order by h.row_version desc limit 1",
            esx3,
        )
        assert restored == [("sync", "source:vc")]
        # esx-2 stays deleted, and no new item is made: the record waits in the review queue.
        assert plan["h2"]["status"] == "suppressed" and plan["h2"]["action"] == "skip"
        assert scalar(database, "select deleted_at is not null from cmdb.ci where id = %s", esx2) is True
        assert scalar(database, "select count(*) from cmdb.ci where name = 'esx-2'") == 1
        queue = ok(await api("GET", "/sync-review?source=vc&status=suppressed"))
        waiting = [as_dict(r) for r in queue["items"]]  # type: ignore[union-attr]
        assert [r["key"] for r in waiting] == ["h2"] and "a person deleted" in str(waiting[0]["message"])
        assert as_dict(waiting[0]["item"])["deleted"] is True, waiting
        # The next run does the same; a person decides to create a new item, and the run after does.
        again = await full_run(api, database, hosts(3))
        assert again["state"] == "done" and scalar(database, "select count(*) from cmdb.ci where name = 'esx-2'") == 1
        ok(await api("POST", f"/sync-review/{waiting[0]['id']}/decide", body={"decision": "create"}, headers=ACTOR))
        made = await full_run(api, database, hosts(3))
        assert made["state"] == "done"
        assert scalar(database, "select count(*) from cmdb.ci where name = 'esx-2' and deleted_at is null") == 1
        assert ok(await api("GET", "/sync-review?source=vc"))["items"] == []

    run(open_mode(database), scenario)


# --- The heartbeat of a daily run -------------------------------------------------------------------------------------


def test_a_daily_run_that_changes_nothing_leaves_no_change_set_of_a_sync(database: str) -> None:
    async def scenario(api: Api) -> None:
        await setup(api, database, 2)
        sql(database, "update cmdb.ci set last_seen_at = now() - interval '2 days' where name like 'esx-%%'")
        syncs = scalar(database, "select count(*) from cmdb.change_set where origin = 'sync'")
        done = await full_run(api, database, hosts(2))
        assert done["state"] == "done" and as_dict(done["counts"])["seen"] == 2
        moved = scalar(database, "select bool_and(last_seen_at > now() - interval '1 hour') from cmdb.ci "
                                 "where name like 'esx-%%'")  # fmt: skip
        assert moved is True
        assert scalar(database, "select count(*) from cmdb.change_set where origin = 'sync'") == syncs
        assert scalar(database, "select count(*) from recon.run_change_set where run_id = %s", done["id"]) == 0

    run(open_mode(database), scenario)


# --- Tables -----------------------------------------------------------------------------------------------------------


def test_new_tables_have_policies_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        secured = conn.execute(
            b"select c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'recon' and c.relname = 'source_silence'"
        ).fetchone()
        assert secured == (True,)
        policies = {r[0] for r in conn.execute(b"select tablename from pg_policies where schemaname = 'recon'")}
        assert "source_silence" in policies
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'recon' and p.prosecdef"
        ).fetchall()
        assert definers == []


# --- Review: a source that cannot see the records of another source ---------------------------------------------------


def test_an_item_another_source_may_see_beyond_the_write_scope_of_the_run_is_not_retired(
    database: str, key: TestKey
) -> None:
    """The records of a source are visible only to callers with write access to its organization. A run of a unit's
    source cannot see that a source of another organization matched the item (with no claim of it yet): it must not
    retire or delete the item, only drop its own claims."""
    admin = user(key, "ada", "admin")
    feeder = machine(key, "vc-feeder", "importer")
    ot_feeder = machine(key, "ot-feeder", "importer")

    async def scenario(api: Api) -> None:
        it = ok(await api("POST", "/organizations", body={"name": "IT"}, token=admin, headers=ACTOR), 201)["id"]
        ot = ok(await api("POST", "/organizations", body={"name": "OT"}, token=admin, headers=ACTOR), 201)["id"]
        # The feeder of OT may read the items of IT, not write them.
        for subject, where, level in (("sub-vc-feeder", it, "write"), ("sub-ot-feeder", ot, "write"),
                                      ("sub-ot-feeder", it, "read")):  # fmt: skip
            grant = {"subject": subject, "organization_id": where, "level": level}
            ok(await api("POST", "/grants", token=admin, headers=ACTOR, body=grant), 201)
        ok(await api("PUT", "/write-scope", body={"checked": True}, token=admin, headers=ACTOR))
        ok(await api("PUT", "/read-scope", body={"checked": True}, token=admin, headers=ACTOR))
        await new_source(
            api, str(it), token=admin, subject="sub-vc-feeder", on_missing="retire", missing_grace_runs=1,
            stop_missing_pct=None,
        )  # fmt: skip
        await allow_create(api, "vc", "host", token=admin)
        first = await send(api, "vc", hosts(2), token=feeder, full=True)
        await process(database)
        await approve(api, first, admin)
        await process(database)
        esx1 = ci_named(database, "esx-1")
        esx2 = ci_named(database, "esx-2")
        # While no source is hidden from the run, its policy applies.
        alone = await send(api, "vc", hosts(1), token=feeder, full=True)
        await process(database)
        assert (await get_run(api, alone, admin))["state"] == "done"
        assert lifecycle(database, esx2) == "retired"

        # A source of OT matches esx-1 (its first run waits for approval: no claim yet).
        await new_source(api, str(ot), "ot", token=admin, subject="sub-ot-feeder")
        seen = await send(api, "ot", [host("o1", "esx-1", "SN-1")], token=ot_feeder)
        await process(database)
        assert (await get_run(api, seen, admin))["state"] == "planned"
        assert scalar(database, "select ci_id::text from recon.source_record where external_key = 'o1'") == esx1

        gone = await send(api, "vc", [host("h3", "esx-3", "SN-3")], token=feeder, full=True)
        await process(database)
        assert (await get_run(api, gone, admin))["state"] == "done"
        plan = await items(api, gone, admin)
        assert plan["h1"]["action"] == "missing" and "hidden" in str(plan["h1"]["note"])
        assert lifecycle(database, esx1) == "active"
        assert claims_of(database, esx1) == 0

    run(oidc(database), scenario, FakeIssuer([key]))
