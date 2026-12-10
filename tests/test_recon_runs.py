"""Reconciliation, step 13: what the Sync runs page reads (roadmap 4.8, migration 0041).

- The records of a run with an error, alone (`errors=true`): refused by the plan or by the apply step.
- The change sets a run wrote, one per batch, with the items each one created or updated (links to their history).
- A run that waits for a person keeps its stop reason; a page of runs filters by source and state.
- With reading by organization on, a unit user sees only the runs, records and change sets of the sources whose
  organization they may write.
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
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import allow_create, get_run, machine, ok, process, rec, scalar, send, user
from test_tenancy_rls import build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon runs test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-runs-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_runs_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def host(key: str, name: str, cls: str = "server") -> dict[str, object]:
    return rec(key, {"class": cls, "name": name, "lifecycle": "active", "identifiers": {"serial_number": key}})


def test_a_run_shows_its_errors_alone_and_the_change_sets_it_wrote(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = str(ok(await api("POST", "/organizations", body={"name": "IT"}, headers=ACTOR), 201)["id"])
        body = {"code": "vc", "label": "vCenter", "kind": "push", "organization_id": org}
        ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)
        await allow_create(api, "vc", "host")
        records = [host("SN-1", "runs-1"), host("SN-2", "runs-2"), host("SN-3", "runs-3", cls="kiosk")]
        rid = await send(api, "vc", records)
        await process(database)
        held = await get_run(api, rid)
        assert held["state"] == "planned" and "first run" in str(held["stop_reason"])

        # The records with an error, alone.
        errors = ok(await api("GET", f"/sync-runs/items?run_id={rid}&errors=true"))
        found = [as_dict(i) for i in errors["items"]]  # type: ignore[union-attr]
        assert [i["key"] for i in found] == ["SN-3"]
        assert found[0]["action"] == "error" and 'unknown class "kiosk"' in str(found[0]["messages"])
        every = ok(await api("GET", f"/sync-runs/items?run_id={rid}"))
        assert len(every["items"]) == 3  # type: ignore[arg-type]
        # No change set before the run is applied.
        assert ok(await api("GET", f"/sync-runs/change-sets?run_id={rid}")) == {"run_id": rid, "change_sets": []}

        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        await process(database)
        done = await get_run(api, rid)
        assert done["state"] == "done" and as_dict(done["counts"])["created"] == 2

        sets = ok(await api("GET", f"/sync-runs/change-sets?run_id={rid}"))
        writes = [as_dict(c) for c in sets["change_sets"] if as_dict(c)["kind"] == "write"]  # type: ignore[union-attr]
        assert len(writes) == 1
        write = writes[0]
        assert write["items"] == 2 and write["origin"] == "sync" and write["actor"] == "source:vc"
        names = sorted(str(as_dict(i)["name"]) for i in write["first_items"])  # type: ignore[union-attr]
        assert names == ["runs-1", "runs-2"]
        assert scalar(database, "select count(*) from cmdb.ci_history where change_set_id = %s", write["id"]) == 2

        # A filter by source and state; a run in review mode waits with its reason.
        again = await send(api, "vc", [host("SN-1", "runs-1"), host("SN-4", "runs-4")], mode="review")
        await process(database)
        planned = ok(await api("GET", "/sync-runs?source=vc&state=planned"))
        assert [as_dict(r)["id"] for r in planned["items"]] == [again]  # type: ignore[union-attr]
        assert as_dict(planned["items"][0])["stop_reason"]  # type: ignore[index]
        assert ok(await api("GET", "/sync-runs?source=vc&state=done"))["items"] != []

        missing = await api("GET", "/sync-runs/change-sets?run_id=999999")
        assert missing.status == 404

    run(open_mode(database), scenario)


def test_a_unit_user_sees_only_the_runs_they_may_read(database: str, key: TestKey) -> None:
    e = build(database)
    admin = user(key, "ada", "admin")
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "importer")
    retail_feeder = machine(key, "retail-feeder", "importer")

    async def scenario(api: Api) -> None:
        grant = {"subject": "sub-retail-feeder", "organization_id": e.retail, "level": "write"}
        ok(await api("POST", "/grants", token=admin, headers=ACTOR, body=grant), 201)
        for code, org, subject in (("alpha-src", e.retail, "sub-retail-feeder"), ("zeta-src", e.health, "sub-zelda")):
            body = {"code": code, "label": code.upper(), "kind": "push", "organization_id": org, "subject": subject}
            ok(await api("POST", "/sources", token=admin, headers=ACTOR, body=body), 201)
        zrun = await send(api, "zeta-src", [rec("zeta-secret-key", {"owner": "zeta-canary"}, "vm")], zelda)
        arun = await send(api, "alpha-src", [rec("a1", {"name": "a1"}, "vm")], retail_feeder)
        await process(database)

        listed = ok(await api("GET", "/sync-runs", token=alma))
        assert [as_dict(r)["id"] for r in listed["items"]] == [arun]  # type: ignore[union-attr]
        assert ok(await api("GET", "/sync-runs?source=zeta-src", token=alma))["items"] == []
        assert ok(await api("GET", f"/sync-runs?run_id={zrun}", token=alma))["items"] == []
        for path in (f"/sync-runs/items?run_id={zrun}", f"/sync-runs/change-sets?run_id={zrun}"):
            reply = await api("GET", path, token=alma)
            assert reply.status == 404, (path, reply.body)
            assert "zeta" not in json.dumps(reply.body).lower()
        ok(await api("GET", f"/sync-runs/change-sets?run_id={arun}", token=alma))
        ok(await api("GET", f"/sync-runs/items?run_id={arun}&errors=true", token=alma))
        # The silent sources too: only those whose runs the user may read say so.
        with psycopg.connect(database) as conn:
            conn.execute(b"update recon.source set created_at = now() - interval '3 days'")
            conn.execute(b"update recon.run set state = 'cancelled', ended_at = now()")
            conn.execute(b"select recon.check_silent_sources()")
        sources = {as_dict(s)["code"]: as_dict(s) for s in (await api("GET", "/sources", token=alma)).body}  # type: ignore[union-attr]
        assert sources["alpha-src"]["silent_since"] is not None
        assert sources["zeta-src"]["silent_since"] is None
        # The administrator sees every run.
        every = ok(await api("GET", "/sync-runs", token=admin))
        assert {as_dict(r)["id"] for r in every["items"]} >= {arun, zrun}  # type: ignore[union-attr]

    run(oidc(database), scenario, FakeIssuer([key]))
