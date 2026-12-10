"""Reconciliation: follow-ups of the reviews of phase 4 (migration 0041).

1. The review queue gives the raw payload of a record only to a caller who may read the records of its source
   (`recon.may_read_payload`, as the explain panel); else the payload is null.
2. A file sent to the import by hand and not imported within 24 hours is cancelled by a daily job: its records stop
   counting as a source that sees an item. The rule that lets the sender read the records of their file also checks
   the source of the row, and stays a subquery computed once per query.
3. Running a schedule now, or turning it on or off, needs the administrator role when sign-in is on (ADR 0010).
4. A scoped importer who changes or adds a source gets 403 with a clear message, not 500.
5. The default mapping of a connector never overwrites a mapping an administrator saved meanwhile.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import threading
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg.types.json import Jsonb

from cairn import migrate
from cairn.config import Settings
from cairn.recon import store
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import allow_create, get_run, ok, process, rec, refused, scalar, send, user
from test_tenancy_rls import build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon follow-up test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-followups-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_followups_{time.monotonic_ns()}"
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


def source_body(code: str, org: str, **more: object) -> dict[str, object]:
    return {"code": code, "label": code.upper(), "kind": "push", "organization_id": org, **more}


# --- 1. The payload of the review queue ------------------------------------------------------------------------------


def test_the_review_queue_gives_the_payload_only_to_callers_who_may_read_the_records(
    database: str, key: TestKey
) -> None:
    e = build(database)
    admin = user(key, "ada", "admin")
    writer = user(key, "alma", "product-owner")  # write grant on Alpha Retail
    reader = user(key, "alma", "risk-manager")  # the same grant, with a role that only reads

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/sources", token=admin, headers=ACTOR, body=source_body("alpha-src", e.retail)), 201)
        rid = ok(await api("POST", "/sources/alpha-src/runs", body={}, token=admin, headers=ACTOR), 201)["id"]
        batch = {"records": [{"type": "vm", "key": "r1", "payload": {"name": "r1", "folder": "payload-canary"}}]}
        ok(await api("POST", f"/sources/alpha-src/runs/{rid}/records", body=batch, token=admin, headers=ACTOR))
        ok(await api("POST", f"/sources/alpha-src/runs/{rid}/complete", body={"counts": {"vm": 1}}, token=admin))
        sql(database, "update recon.source_record set status = 'unmatched' where external_key = 'r1'")

        for tok, payload in (
            (admin, {"name": "r1", "folder": "payload-canary"}),
            (writer, {"name": "r1", "folder": "payload-canary"}),
            (reader, None),
        ):
            page = ok(await api("GET", "/sync-review?source=alpha-src", token=tok))
            found = [as_dict(i) for i in page["items"]]  # type: ignore[union-attr]
            assert [i["key"] for i in found] == ["r1"], found
            assert found[0]["payload"] == payload

    run(oidc(database), scenario, FakeIssuer([key]))


# --- 2. Files left in the import by hand -----------------------------------------------------------------------------

FILE = "class,name\nserver,left-behind\n"


async def upload_and_plan(api: Api, url: str, csv: str) -> int:
    found = ok(await api("POST", "/sources/manual-import/files", body=csv, headers=ACTOR), 201)
    rid = int(str(as_dict(found["run"])["id"]))
    ok(await api("POST", f"/sync-runs/plan?run_id={rid}", headers=ACTOR))
    await process(url)
    return rid


def test_a_file_not_imported_within_a_day_is_cancelled_and_its_records_stop_counting(database: str) -> None:
    async def scenario(api: Api) -> None:
        old = await upload_and_plan(api, database, FILE)
        recent = await upload_and_plan(api, database, "class,name\nserver,still-fresh\n")
        opened = int(str(as_dict(ok(await api("POST", "/sources/manual-import/files", body=FILE, headers=ACTOR), 201)
                                 ["run"])["id"]))  # fmt: skip
        assert scalar(database, "select state from recon.run where id = %s", old) == "planned"
        assert scalar(database, "select count(*) from recon.source_record where last_seen_run = %s "
                                "and dropped_run is null", old) == 1  # fmt: skip
        with psycopg.connect(database) as conn:
            conn.execute(
                b"update recon.run set started_at = now() - interval '25 hours' where id = any (%s)", ([old, opened],)
            )

        assert scalar(database, "select count(*) from jobs.job_schedule where kind = 'recon.expire_uploads'") == 1
        sql(database, "insert into jobs.job (kind, payload, created_by) values ('recon.expire_uploads', '{}', 'test')")
        assert await process(database) == 1
        result = scalar(database, "select result from jobs.job where kind = 'recon.expire_uploads'")
        assert as_dict(result)["expired"] == 2

        for rid in (old, opened):
            run_row = ok(await api("GET", f"/sync-runs?run_id={rid}"))["items"][0]  # type: ignore[index]
            assert as_dict(run_row)["state"] == "cancelled"
            assert "not imported within 24 hours" in str(as_dict(run_row)["message"])
        assert scalar(database, "select count(*) from recon.run_record where run_id = %s", opened) == 0
        # The records of the old file no longer count as a source that sees an item.
        assert scalar(database, "select count(*) from recon.source_record where last_seen_run = %s "
                                "and dropped_run is null", old) == 0  # fmt: skip
        assert scalar(database, "select state from recon.run where id = %s", recent) == "planned"
        # Nothing was written to items.
        assert scalar(database, "select count(*) from cmdb.ci where name in ('left-behind', 'still-fresh')") == 0

    run(open_mode(database), scenario)


def test_the_sender_reads_only_the_records_of_their_file_in_its_own_source(database: str) -> None:
    e = build(database)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        org = e.health
        conn.execute(
            b"insert into recon.source (code, label, kind, org_id) values ('zeta-src', 'Zeta', 'push', %s)", (org,)
        )
        upload = conn.execute(
            b"insert into recon.run (source_id, state, own_records, run_as_subject, run_as_roles, started_by) "
            b"select id, 'planned', true, 'sub-alma', '{importer}', 'alma' from recon.source "
            b"where code = 'manual-import' returning id"
        ).fetchone()
        assert upload is not None
        for code, key_ in (("manual-import", "mine"), ("zeta-src", "tie-canary")):
            conn.execute(
                b"insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash, "
                b"first_seen_run, last_seen_run, last_changed_run) "
                b"select s.id, 'row', %s, '{}', '\\x00', %s, %s, %s from recon.source s where s.code = %s",
                (key_, upload[0], upload[0], upload[0], code),
            )
    with psycopg.connect(database) as conn:
        conn.execute(b"select rights.set_caller(array['importer'], 'sub-alma')")
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        keys = conn.execute(b"select external_key from recon.source_record order by 1").fetchall()
        assert keys == [("mine",)]
        # The rule is still a subquery computed once per query, not once per row.
        plan = "\n".join(str(r[0]) for r in conn.execute(b"explain select * from recon.source_record").fetchall())
        assert "hashed subplan" in plan.lower(), plan


# --- 3. Schedules: administrators only ------------------------------------------------------------------------------


def test_only_an_administrator_runs_a_schedule_or_turns_it_off_when_sign_in_is_on(database: str, key: TestKey) -> None:
    admin = user(key, "ada", "admin")
    others = [user(key, "pete", "product-owner"), user(key, "ian", "importer")]

    async def scenario(api: Api) -> None:
        for tok in others:
            refused(await api("POST", "/jobs/schedules/cleanup_old_jobs/run", token=tok), 403, "administrator")
            refused(
                await api("PATCH", "/jobs/schedules/cleanup_old_jobs", body={"enabled": False}, token=tok),
                403,
                "administrator",
            )
        assert scalar(database, "select count(*) from jobs.schedule_event") == 0
        ok(await api("POST", "/jobs/schedules/cleanup_old_jobs/run", token=admin), 201)
        assert (
            ok(await api("PATCH", "/jobs/schedules/cleanup_old_jobs", body={"enabled": False}, token=admin))["enabled"]
            is False
        )

    run(oidc(database), scenario, FakeIssuer([key]))

    async def open_scenario(api: Api) -> None:
        ok(await api("POST", "/jobs/schedules/cleanup_old_jobs/run", headers=ACTOR), 201)

    run(open_mode(database), open_scenario)


# --- 4. A scoped importer and the sources ---------------------------------------------------------------------------


def test_a_scoped_importer_who_changes_a_source_gets_403(database: str, key: TestKey) -> None:
    e = build(database)
    admin = user(key, "ada", "admin")
    zelda = user(key, "zelda", "importer")

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/sources", token=admin, headers=ACTOR, body=source_body("zeta-src", e.health)), 201)
        refused(await api("PATCH", "/sources/zeta-src", body={"label": "x"}, token=zelda), 403, "only an administrator")
        refused(await api("POST", "/sources", body=source_body("zeta-2", e.health), token=zelda), 403, "administrator")
        assert scalar(database, "select label from recon.source where code = 'zeta-src'") == "ZETA-SRC"

    run(oidc(database), scenario, FakeIssuer([key]))


# --- 5. The default mapping of a connector --------------------------------------------------------------------------

ADMIN_ROWS = [{"record_type": "host", "target": "identity", "may_create": True}]
DEFAULT_ROWS = [{"record_type": "node", "target": "identity", "may_create": False}]


def mapping_types(url: str) -> list[object]:
    with psycopg.connect(url) as conn:
        found = conn.execute(
            b"select m.record_type from recon.source_mapping m join recon.source s on s.id = m.source_id "
            b"where s.code = 'oc' order by 1"
        ).fetchall()
    return [r[0] for r in found]


def default_mapping(url: str) -> object:
    """What the job `recon.collect` runs, in its own transaction (a change set of origin `job`, no roles)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('connector:openshift', null, null, null, 'job')")
        row = conn.execute(store.SET_DEFAULT_MAPPING.encode(), {"code": "oc", "rows": Jsonb(DEFAULT_ROWS)}).fetchone()
    return None if row is None else row[0]


def test_the_default_mapping_never_overwrites_a_mapping_saved_meanwhile(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = str(ok(await api("POST", "/organizations", body={"name": "IT"}, headers=ACTOR), 201)["id"])
        ok(await api("POST", "/sources", body=source_body("oc", org), headers=ACTOR), 201)

    run(open_mode(database), scenario)

    # No mapping yet: the default one is written.
    assert default_mapping(database) is not None
    assert mapping_types(database) == ["node"]

    # An administrator saves a mapping while the job runs: the job waits for the lock, then keeps it.
    sql(database, "delete from recon.source_mapping")
    admin = psycopg.connect(database)
    try:
        admin.execute(b"select cmdb.begin_change('ada')")
        admin.execute(b"select recon.set_mapping('oc', %s, null)", (Jsonb(ADMIN_ROWS),))
        answer: list[object] = []
        job = threading.Thread(target=lambda: answer.append(default_mapping(database)))
        job.start()
        job.join(1.0)
        assert job.is_alive(), "the default mapping must wait for the lock of the source"
        admin.commit()
        job.join(10.0)
        assert not job.is_alive()
    finally:
        admin.close()
    assert answer == [None]
    assert mapping_types(database) == ["host"]

    # A source with a mapping keeps it.
    assert default_mapping(database) is None
    assert mapping_types(database) == ["host"]


# --- Added in review: a run that applies is never expired; change sets hide items of other organizations -----------


def test_a_file_run_that_applies_or_matches_is_never_expired(database: str) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        ids: dict[str, int] = {}
        for state in ("applying", "matching", "done"):
            row = conn.execute(
                b"insert into recon.run (source_id, state, own_records, run_as_subject, run_as_roles, started_by, "
                b"started_at) select id, %s, true, 'sub-alma', '{importer}', 'alma', now() - interval '3 days' "
                b"from recon.source where code = 'manual-import' returning id",
                (state,),
            ).fetchone()
            assert row is not None
            ids[state] = row[0]
        found = conn.execute(b"select recon.expire_uploads(24)").fetchone()
        assert found is not None and found[0]["expired"] == 0
        for state, rid in ids.items():
            assert conn.execute(b"select state from recon.run where id = %s", (rid,)).fetchone() == (state,)


def test_the_change_sets_of_a_run_hide_the_items_a_unit_user_may_not_read(database: str) -> None:
    e = build(database)

    async def scenario(api: Api) -> int:
        grant = {"subject": "sub-retail-feeder", "organization_id": e.retail, "level": "write"}
        ok(await api("POST", "/grants", headers=ACTOR, body=grant), 201)
        body = source_body("alpha-src", e.retail, subject="sub-retail-feeder")
        ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)
        await allow_create(api, "alpha-src", "host")
        records = [
            rec(k, {"class": "server", "name": n, "lifecycle": "active", "identifiers": {"serial_number": k}})
            for k, n in (("SN-L1", "kept-item"), ("SN-L2", "moved-canary"))
        ]
        rid = await send(api, "alpha-src", records)
        await process(database)
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        await process(database)
        assert (await get_run(api, rid))["state"] == "done"
        return rid

    rid = run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(b"update cmdb.ci set org_id = %s where name = 'moved-canary'", (e.health,))
    with psycopg.connect(database) as conn:
        conn.execute(b"select rights.set_caller(array['product-owner'], 'sub-alma')")
        row = conn.execute(b"select recon.run_change_sets_json(%s)", (rid,)).fetchone()
    assert row is not None and row[0] is not None
    writes = [c for c in row[0]["change_sets"] if c["kind"] == "write"]
    assert len(writes) == 1
    assert writes[0]["items"] == 1
    assert [i["name"] for i in writes[0]["first_items"]] == ["kept-item"]
    assert "moved-canary" not in json.dumps(row[0])
