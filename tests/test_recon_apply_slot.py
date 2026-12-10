"""Reconciliation, step 4: the apply slot and the heartbeat of items (ADR 0031, migration 0035).

- A run whose job gave up while it was applying does not hold the apply slot forever: the job of the next run that
  waits for the slot adds its job again, and it goes on from its last batch.
- A batch of a run cannot commit while another run matches and plans under the apply lock.
- A daily run of the same data only moves the heartbeat of its items (`last_seen_at`): no version, no history.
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
from cairn.recon import store
from test_auth import Api, run
from test_recon_apply import (
    approve,
    ci_named,
    counts,
    first_run,
    host,
    new_source,
    open_mode,
)
from test_recon_match import allow_create, get_run, new_org, process, scalar, send


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_slot_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def test_an_applying_run_whose_job_gave_up_is_resumed_by_the_next_run(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it, "one")
        await new_source(api, it, "two")
        await allow_create(api, "one", "host")
        await allow_create(api, "two", "host")
        r1 = await send(api, "one", [host(f"a{n}", f"esx-a{n}", f"SN-A{n}") for n in range(1, 4)])
        await process(database)
        await approve(api, r1)
        with psycopg.connect(database) as conn:
            conn.execute(
                b"update jobs.job set payload = payload || '{\"batch_size\": 1}' "
                b"where kind = 'recon.run' and state = 'queued'"
            )
        # The job of run one stops for good after its first batch (its last attempt): the run stays applying.
        with psycopg.connect(database) as conn:
            conn.execute(b"update jobs.job set max_attempts = 1 where kind = 'recon.run' and state = 'queued'")
        kill = """
select case when %(batch)s::int = 2 and pg_terminate_backend(pg_backend_pid()) then null::jsonb
            else recon.apply_batch(%(run)s::bigint, %(batch)s::int, %(one_by_one)s::boolean) end
"""
        saved = store.APPLY_BATCH
        store.APPLY_BATCH = kill
        try:
            await process(database)
        finally:
            store.APPLY_BATCH = saved
        stopped = await get_run(api, r1)
        assert stopped["state"] == "applying"
        assert scalar(database, "select count(*) from jobs.job where state in ('queued', 'running')") == 0

        # The first run of source two: its job finds the slot held, adds the job of run one again, and waits.
        r2 = await send(api, "two", [host("b", "esx-b", "SN-B")])
        await process(database)
        assert (await get_run(api, r1))["state"] == "done"
        assert scalar(database, "select count(*) from cmdb.ci where name like 'esx-a%%'") == 3
        assert scalar(database, "select max(row_version) from cmdb.ci where name like 'esx-a%%'") == 1
        assert (await get_run(api, r2))["state"] == "loaded"
        with psycopg.connect(database) as conn:
            conn.execute(b"update jobs.job set run_after = now() where kind = 'recon.run' and state = 'queued'")
        await process(database)
        assert (await get_run(api, r2))["state"] == "planned"  # the first run of source two waits for a person

    run(open_mode(database), scenario)


def test_a_batch_waits_while_another_run_matches_under_the_apply_lock(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        await allow_create(api, "vc", "host")
        rid = await send(api, "vc", [host("h1", "esx-1", "SN-1")])
        await process(database)
        await approve(api, rid)
        with psycopg.connect(database) as conn:
            # Planned and cut into batches, not applied yet.
            conn.execute(b"select recon.prepare_run(%s)", (rid,))
            conn.execute(b"select recon.match_run(%s)", (rid,))
            conn.execute(b"select recon.plan_run(%s)", (rid,))
            conn.execute(b"select recon.start_apply(%s, 1000)", (rid,))
            conn.execute(b"delete from jobs.job where kind = 'recon.run' and state = 'queued'")
        with psycopg.connect(database) as holder, psycopg.connect(database) as batch:
            holder.execute(b"select recon.apply_lock()")  # another run matches and plans
            batch.execute(b"set lock_timeout = '200ms'")
            batch.execute(b"select cmdb.begin_change('source:vc', null, null, null, 'sync')")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                batch.execute(b"select recon.apply_batch(%s, 1, false)", (rid,))
            batch.rollback()
            holder.rollback()
            batch.execute(b"select cmdb.begin_change('source:vc', null, null, null, 'sync')")
            batch.execute(b"select recon.apply_batch(%s, 1, false)", (rid,))
        assert scalar(database, "select count(*) from cmdb.ci where name = 'esx-1'") == 1

    run(open_mode(database), scenario)


def test_a_daily_run_of_the_same_data_only_moves_the_heartbeat(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        await allow_create(api, "vc", "host")
        records = [host("h1", "esx-1", "SN-1"), host("h2", "esx-2", "SN-2")]
        await first_run(api, database, records)
        esx = ci_named(database, "esx-1")
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('setup')")
            conn.execute(b"update cmdb.ci set last_seen_at = now() - interval '2 days' where name like 'esx-%'")
        before = counts(database)
        version = scalar(database, "select row_version from cmdb.ci where id = %s", esx)

        rid = await send(api, "vc", records)
        await process(database)
        done = await get_run(api, rid)
        assert done["state"] == "done"
        assert scalar(database, "select count(*) from recon.run_seen where run_id = %s", rid) == 2
        moved = scalar(database, "select last_seen_at > now() - interval '1 hour' from cmdb.ci where id = %s", esx)
        assert moved is True
        # No version, no history, no claim: only the change set of the heartbeat batch (cmdb asks for one).
        after = counts(database)
        for table in ("cmdb.ci_history", "cmdb.ci_identifier", "recon.ci_attr_claim", "recon.rel_claim"):
            assert after[table] == before[table]
        assert scalar(database, "select row_version from cmdb.ci where id = %s", esx) == version

    run(open_mode(database), scenario)
