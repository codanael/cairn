"""Reconciliation, step 1: sources, runs and raw records (roadmap 4.1, part 1, ADR 0028, migration 0032).

An administrator adds sources; every change is in the history of the source. A machine client whose subject is the
source's sends records with the push API: open a run, send batches (a batch sent twice changes nothing), complete with
the counts; wrong counts fail the run. Another client gets 403. With reading by organization on, a unit user sees no
run or record of a source outside their write scope. Nothing in the schema `recon` is SECURITY DEFINER, and every table
has row level security.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon test", "X-Change-Ticket": "CHG-41"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def user(key: TestKey, name: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=name, sub=f"sub-{name}"))


def machine(key: TestKey, client: str, *roles: str) -> str:
    """A client-credentials token of the service account of `client`; its subject is `sub-<client>`."""
    return mint(
        key,
        claims(
            realm_access={"roles": list(roles)},
            preferred_username=f"service-account-{client}",
            client_id=client,
            azp=client,
            sub=f"sub-{client}",
        ),
    )


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def refused(reply: Answer, code: int, *words: str) -> None:
    assert reply.status == code, (reply.status, reply.body)
    text = json.dumps(reply.body)
    for word in words:
        assert word in text, (word, text)


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


async def new_org(api: Api, name: str, token: str | None = None) -> str:
    reply = await api("POST", "/organizations", body={"name": name}, headers=ACTOR, token=token)
    return str(ok(reply, 201)["id"])


def source_body(code: str, org: str, **more: object) -> dict[str, object]:
    return {"code": code, "label": code.upper(), "kind": "push", "organization_id": org, **more}


def records(kind: str, *keys: str, version: int = 1) -> dict[str, object]:
    return {"records": [{"type": kind, "key": k, "payload": {"name": k, "v": version}} for k in keys]}


# --- AC1: the push API -----------------------------------------------------------------------------------------------


def test_ac1_a_machine_client_opens_a_run_sends_two_batches_and_completes(database: str, key: TestKey) -> None:
    feeder = machine(key, "vc-feeder", "importer")
    admin = user(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        org = await new_org(api, "IT", admin)
        ok(
            await api("POST", "/sources", body=source_body("vcenter-dc1", org, subject="sub-vc-feeder"), token=admin),
            201,
        )

        run_ = ok(
            await api("POST", "/sources/vcenter-dc1/runs", body={"full": True, "record_types": ["vm"]}, token=feeder),
            201,
        )
        assert run_["state"] == "open" and run_["full"] is True and run_["source"] == "vcenter-dc1"
        assert run_["started_by"] == "service-account-vc-feeder"
        rid = run_["id"]
        first = ok(
            await api(
                "POST", f"/sources/vcenter-dc1/runs/{rid}/records", body=records("vm", "vm-1", "vm-2"), token=feeder
            )
        )
        assert first == {"run_id": rid, "accepted": 2, "written": 2, "new": 2, "changed": 0, "received": 2}
        host = {"type": "host", "key": "h-1", "payload": {}, "links": [{"to": "x"}]}
        batch2 = {"records": [*records("vm", "vm-3")["records"], host]}  # type: ignore[misc]
        second = ok(await api("POST", f"/sources/vcenter-dc1/runs/{rid}/records", body=batch2, token=feeder))
        assert second["received"] == 4
        # The same batch again: nothing changes, not even a row version. Until complete, the records are staged.
        versions = "select string_agg(xmin::text, ',' order by external_key) from recon.run_record"
        seen = scalar(database, versions)
        again = ok(
            await api(
                "POST", f"/sources/vcenter-dc1/runs/{rid}/records", body=records("vm", "vm-1", "vm-2"), token=feeder
            )
        )
        assert again["written"] == 0 and again["received"] == 4
        assert (
            scalar(database, "select string_agg(xmin::text, ',' order by external_key) from recon.run_record") == seen
        )
        assert scalar(database, "select count(*) from recon.run_record") == 4
        assert scalar(database, "select count(*) from recon.source_record") == 0

        done = ok(
            await api(
                "POST", f"/sources/vcenter-dc1/runs/{rid}/complete", body={"counts": {"vm": 3, "host": 1}}, token=feeder
            )
        )
        assert done["state"] == "loaded" and done["received"] == {"vm": 3, "host": 1}
        assert done["expected"] == {"vm": 3, "host": 1} and done["loaded_at"] is not None
        assert scalar(database, "select count(*) from recon.source_record") == 4
        assert scalar(database, "select count(*) from recon.run_record") == 0
        # A completed run takes no more records.
        refused(
            await api("POST", f"/sources/vcenter-dc1/runs/{rid}/records", body=records("vm", "vm-9"), token=feeder),
            422,
            "the run is loaded",
        )

        # The loaded run blocks the next one until it is matched (step 2) or cancelled.
        refused(await api("POST", "/sources/vcenter-dc1/runs", body={}, token=feeder), 422, f"run {rid}, loaded")
        ok(await api("POST", f"/sources/vcenter-dc1/runs/{rid}/abort", token=feeder))
        # The next run: one record changes, one stays, one is new.
        nxt = ok(await api("POST", "/sources/vcenter-dc1/runs", body={}, token=feeder), 201)["id"]
        body = {
            "records": [
                {"type": "vm", "key": "vm-1", "payload": {"name": "vm-1", "v": 2}},
                {"type": "vm", "key": "vm-2", "payload": {"name": "vm-2", "v": 1}},
                {"type": "vm", "key": "vm-4", "payload": {"name": "vm-4", "v": 1}},
            ]
        }
        batch = ok(await api("POST", f"/sources/vcenter-dc1/runs/{nxt}/records", body=body, token=feeder))
        assert batch == {"run_id": nxt, "accepted": 3, "written": 3, "new": 1, "changed": 1, "received": 3}
        ok(await api("POST", f"/sources/vcenter-dc1/runs/{nxt}/complete", body={"counts": {"vm": 3}}, token=feeder))
        with psycopg.connect(database) as conn:
            rows = dict(
                conn.execute(
                    b"select external_key, array[first_seen_run, last_seen_run, last_changed_run] "
                    b"from recon.source_record where record_type = 'vm'"
                ).fetchall()
            )
        assert rows["vm-1"] == [rid, nxt, nxt]
        assert rows["vm-2"] == [rid, nxt, rid]
        assert rows["vm-3"] == [rid, rid, rid]
        assert rows["vm-4"] == [nxt, nxt, nxt]

        page = ok(await api("GET", f"/sync-runs?run_id={rid}", token=feeder))
        assert [r["id"] for r in page["items"]] == [rid]  # type: ignore[union-attr]
        page = ok(await api("GET", "/sync-runs?source=vcenter-dc1", token=admin))
        assert [as_dict(r)["id"] for r in page["items"]] == [nxt, rid]  # type: ignore[union-attr]
        assert page["more"] is False
        source = ok(await api("GET", "/sources/vcenter-dc1", token=feeder))
        assert as_dict(source["last_run"])["id"] == nxt
        # Cancelling a loaded run keeps its records: they arrived complete.
        assert scalar(database, "select count(*) from recon.source_record") == 5
        # A record twice in one batch is refused.
        ok(await api("POST", f"/sources/vcenter-dc1/runs/{nxt}/abort", token=feeder))
        third = ok(await api("POST", "/sources/vcenter-dc1/runs", body={}, token=feeder), 201)["id"]
        twice = records("vm", "vm-5", "vm-5")
        refused(
            await api("POST", f"/sources/vcenter-dc1/runs/{third}/records", body=twice, token=feeder),
            422,
            "vm vm-5 twice",
        )

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac2_complete_with_wrong_counts_fails_the_run(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "IT")
        ok(await api("POST", "/sources", body=source_body("ldap-main", org), headers=ACTOR), 201)
        rid = ok(await api("POST", "/sources/ldap-main/runs", body={"full": True}, headers=ACTOR), 201)["id"]
        ok(
            await api(
                "POST", f"/sources/ldap-main/runs/{rid}/records", body=records("person", "p1", "p2"), headers=ACTOR
            )
        )
        refused(
            await api("POST", f"/sources/ldap-main/runs/{rid}/complete", body={"counts": {"person": 3}}, headers=ACTOR),
            409,
            "person: 3 sent, 2 arrived",
        )
        page = ok(await api("GET", f"/sync-runs?run_id={rid}"))
        failed = as_dict(page["items"][0])  # type: ignore[index]
        assert failed["state"] == "failed" and failed["ended_at"] is not None
        assert "the counts do not match" in str(failed["message"])
        # A failed run takes nothing more, and the source may open a new run.
        refused(
            await api("POST", f"/sources/ldap-main/runs/{rid}/complete", body={"counts": {"person": 2}}, headers=ACTOR),
            422,
            "the run is failed",
        )
        rid2 = ok(await api("POST", "/sources/ldap-main/runs", body={}, headers=ACTOR), 201)["id"]
        # One run at a time.
        refused(await api("POST", "/sources/ldap-main/runs", body={}, headers=ACTOR), 422, f"run {rid2}")
        # An extra type that was not sent fails too; a type with 0 records may be left out or given as 0.
        ok(await api("POST", f"/sources/ldap-main/runs/{rid2}/records", body=records("team", "t1"), headers=ACTOR))
        refused(
            await api(
                "POST",
                f"/sources/ldap-main/runs/{rid2}/complete",
                body={"counts": {"team": 1, "person": 1}},
                headers=ACTOR,
            ),
            409,
            "person: 1 sent, 0 arrived",
        )
        rid3 = ok(await api("POST", "/sources/ldap-main/runs", body={}, headers=ACTOR), 201)["id"]
        ok(await api("POST", f"/sources/ldap-main/runs/{rid3}/records", body=records("team", "t1"), headers=ACTOR))
        done = ok(
            await api(
                "POST",
                f"/sources/ldap-main/runs/{rid3}/complete",
                body={"counts": {"team": 1, "person": 0}},
                headers=ACTOR,
            )
        )
        assert done["state"] == "loaded"
        # The failed runs left the latest state alone: only the records of rid3 are there.
        assert scalar(database, "select string_agg(external_key, ',') from recon.source_record") == "t1"
        ok(await api("POST", f"/sources/ldap-main/runs/{rid3}/abort", headers=ACTOR))
        # Abort: an open run is cancelled; nothing more can be sent.
        rid4 = ok(await api("POST", "/sources/ldap-main/runs", body={}, headers=ACTOR), 201)["id"]
        gone = ok(await api("POST", f"/sources/ldap-main/runs/{rid4}/abort", headers=ACTOR))
        assert gone["state"] == "cancelled" and "cancelled by ada" in str(gone["message"])
        refused(
            await api("POST", f"/sources/ldap-main/runs/{rid4}/records", body=records("team", "t2"), headers=ACTOR),
            422,
            "cancelled",
        )
        # Unknown sources and runs: 404; a run of another source too.
        ok(await api("POST", "/sources", body=source_body("other", org), headers=ACTOR), 201)
        refused(await api("POST", "/sources/nothing/runs", body={}, headers=ACTOR), 404)
        refused(await api("POST", f"/sources/other/runs/{rid3}/abort", headers=ACTOR), 404)
        refused(await api("POST", "/sources/ldap-main/runs/999999/complete", body={"counts": {}}, headers=ACTOR), 404)

    run(open_mode(database), scenario)


def test_ac3_a_token_whose_subject_is_not_the_sources_gets_403(database: str, key: TestKey) -> None:
    admin = user(key, "ada", "admin")
    feeder = machine(key, "vc-feeder", "importer")
    stranger = machine(key, "other-feeder", "importer")
    owner = user(key, "pete", "product-owner")

    async def scenario(api: Api) -> None:
        org = await new_org(api, "IT", admin)
        ok(await api("POST", "/sources", body=source_body("vc", org, subject="sub-vc-feeder"), token=admin), 201)
        ok(await api("POST", "/sources", body=source_body("nobody", org), token=admin), 201)
        for tok in (stranger, owner):
            refused(await api("POST", "/sources/vc/runs", body={}, token=tok), 403, "only the client of this source")
        refused(await api("POST", "/sources/nobody/runs", body={}, token=feeder), 403)
        rid = ok(await api("POST", "/sources/vc/runs", body={}, token=feeder), 201)["id"]
        for tok in (stranger, owner):
            refused(await api("POST", f"/sources/vc/runs/{rid}/records", body=records("vm", "a"), token=tok), 403)
            refused(await api("POST", f"/sources/vc/runs/{rid}/complete", body={"counts": {}}, token=tok), 403)
            refused(await api("POST", f"/sources/vc/runs/{rid}/abort", token=tok), 403)
        # An administrator may send for any source.
        ok(await api("POST", f"/sources/vc/runs/{rid}/records", body=records("vm", "a"), token=admin))
        assert scalar(database, "select count(*) from recon.run_record") == 1
        # A source that is off opens no run.
        ok(await api("PATCH", "/sources/vc", body={"enabled": False}, token=admin))
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", token=feeder))
        refused(await api("POST", "/sources/vc/runs", body={}, token=feeder), 422, "turned off")
        refused(await api("POST", "/sources/manual/runs", body={}, token=admin), 422, "no runs")

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC4: administrators and history ---------------------------------------------------------------------------------


def test_ac4_only_an_administrator_changes_a_source_and_each_change_is_in_the_history(
    database: str, key: TestKey
) -> None:
    admin = user(key, "ada", "admin")
    importer = machine(key, "vc-feeder", "importer")
    owner = user(key, "pete", "product-owner")

    async def scenario(api: Api) -> None:
        org = await new_org(api, "IT", admin)
        org2 = await new_org(api, "Retail", admin)
        body = source_body(
            "vcenter-dc1",
            org,
            kind="connector",
            connector="vcenter",
            subject="sub-vc-feeder",
            config={"settings": {"url": "https://vc1.example.test", "folder": "/DC1"}, "secret_name": "vcenter-dc1"},
        )
        for tok in (importer, owner):
            refused(await api("POST", "/sources", body=body, token=tok, headers=ACTOR), 403, "only an administrator")
        made = ok(await api("POST", "/sources", body=body, token=admin, headers=ACTOR), 201)
        assert made["priority"] == 100 and made["roles"] == ["importer"] and made["on_missing"] == "mark"
        assert made["stop_missing_pct"] == 10 and made["stop_min_records_pct"] == 50
        assert made["first_run_approved"] is False and made["last_run"] is None
        assert as_dict(made["organization"]) == {"id": org, "name": "IT"}
        assert as_dict(made["config"])["secret_name"] == "vcenter-dc1"  # noqa: S105 (a name, not a secret)
        refused(await api("POST", "/sources", body=body, token=admin), 409)

        # Every role reads sources; only administrators read the settings and the history.
        seen = ok(await api("GET", "/sources/vcenter-dc1", token=owner))
        assert seen["config"] is None and seen["subject"] == "sub-vc-feeder"
        listed = [as_dict(s)["code"] for s in (await api("GET", "/sources", token=owner)).body]  # type: ignore[union-attr]
        assert {"manual", "vcenter-dc1"} <= set(listed)
        refused(await api("GET", "/sources/vcenter-dc1/history", token=owner), 403)
        refused(await api("GET", "/sources/nothing", token=owner), 404)

        for tok in (importer, owner):
            refused(await api("PATCH", "/sources/vcenter-dc1", body={"label": "x"}, token=tok), 403)
        v = made["row_version"]
        changed = ok(
            await api(
                "PATCH",
                "/sources/vcenter-dc1",
                body={
                    "label": "vCenter DC1",
                    "organization_id": org2,
                    "stop_missing_pct": None,
                    "row_version": v,
                    "config": {"settings": {"url": "https://vc1b.example.test"}, "secret_name": "vcenter-dc1"},
                },
                token=admin,
                headers=ACTOR,
            )
        )
        assert changed["label"] == "vCenter DC1" and changed["stop_missing_pct"] is None
        assert changed["row_version"] == v + 1  # type: ignore[operator]
        assert as_dict(changed["organization"])["name"] == "Retail"
        refused(await api("PATCH", "/sources/vcenter-dc1", body={"label": "y", "row_version": v}, token=admin), 409)
        # The same values again change nothing and write no history.
        same = ok(await api("PATCH", "/sources/vcenter-dc1", body={"label": "vCenter DC1"}, token=admin))
        assert same["row_version"] == changed["row_version"]

        history = (await api("GET", "/sources/vcenter-dc1/history", token=admin)).body
        assert isinstance(history, list)
        kinds = [(as_dict(h)["kind"], as_dict(h)["op"]) for h in history]
        assert kinds == [("config", "U"), ("source", "U"), ("config", "I"), ("source", "I")]
        newest_source = as_dict(history[1])
        assert as_dict(newest_source["diff"])["label"] == ["VCENTER-DC1", "vCenter DC1"]
        assert as_dict(newest_source["change_set"])["actor"] == "ada"
        assert as_dict(newest_source["change_set"])["reason"] == "recon test"

        # Rules: no secret in the settings, the code and kind never change, the owner must be an active organization.
        secret = {"config": {"settings": {"url": "x", "admin_password": "hunter2"}}}
        refused(await api("PATCH", "/sources/vcenter-dc1", body=secret, token=admin), 422, "no password")
        assert "hunter2" not in json.dumps((await api("GET", "/sources/vcenter-dc1/history", token=admin)).body)
        refused(await api("PATCH", "/sources/vcenter-dc1", body={"code": "x"}, token=admin), 422)
        refused(await api("PATCH", "/sources/vcenter-dc1", body={"organization_id": None}, token=admin), 422)
        refused(
            await api(
                "POST", "/sources", body=source_body("bad-org", "00000000-0000-0000-0000-000000000001"), token=admin
            ),
            422,
            "active organization",
        )
        refused(await api("POST", "/sources", body=source_body("conn", org, kind="connector"), token=admin), 422)
        refused(await api("POST", "/sources", body=source_body("Bad Code", org), token=admin), 422)

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC5: tenancy ----------------------------------------------------------------------------------------------------


def test_ac5_a_unit_user_sees_no_run_or_record_of_a_source_outside_their_write_scope(
    database: str, key: TestKey
) -> None:
    e = build(database)
    admin = user(key, "ada", "admin")
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "importer")
    retail_feeder = machine(key, "retail-feeder", "importer")

    async def scenario(api: Api) -> None:
        ok(
            await api(
                "POST",
                "/grants",
                token=admin,
                headers=ACTOR,
                body={"subject": "sub-retail-feeder", "organization_id": e.retail, "level": "write"},
            ),
            201,
        )
        ok(await api("POST", "/sources", token=admin, body=source_body("zeta-src", e.health, subject="sub-zelda")), 201)
        ok(
            await api(
                "POST", "/sources", token=admin, body=source_body("alpha-src", e.retail, subject="sub-retail-feeder")
            ),
            201,
        )
        ok(
            await api(
                "POST", "/sources", token=admin, body=source_body("zeta-wrong", e.health, subject="sub-retail-feeder")
            ),
            201,
        )
        # Unit B sends a run with a canary payload.
        zrun = ok(await api("POST", "/sources/zeta-src/runs", body={}, token=zelda), 201)["id"]
        canary = {"records": [{"type": "vm", "key": "zeta-secret-vm", "payload": {"owner": "zeta-canary"}}]}
        ok(await api("POST", f"/sources/zeta-src/runs/{zrun}/records", body=canary, token=zelda))
        # The retail client sends its own source, and not a source of unit B even with its subject.
        arun = ok(await api("POST", "/sources/alpha-src/runs", body={}, token=retail_feeder), 201)["id"]
        ok(await api("POST", f"/sources/alpha-src/runs/{arun}/records", body=records("vm", "a1"), token=retail_feeder))
        refused(await api("POST", "/sources/zeta-wrong/runs", body={}, token=retail_feeder), 403, "no write access")
        refused(
            await api("POST", f"/sources/zeta-src/runs/{zrun}/records", body=records("vm", "x"), token=retail_feeder),
            403,
        )

        # alma (unit A) sees both sources, but the organization of unit B's source is hidden, and no run of it.
        sources = {as_dict(s)["code"]: as_dict(s) for s in (await api("GET", "/sources", token=alma)).body}  # type: ignore[union-attr]
        assert sources["zeta-src"]["organization"] is None and sources["zeta-src"]["last_run"] is None
        assert as_dict(sources["alpha-src"]["organization"])["name"] == "Alpha Retail"
        assert as_dict(sources["alpha-src"]["last_run"])["id"] == arun
        for path in (
            "/sync-runs",
            f"/sync-runs?run_id={zrun}",
            "/sync-runs?source=zeta-src",
            "/sources",
            "/sources/zeta-src",
        ):
            reply = await api("GET", path, token=alma)
            assert reply.status == 200, (path, reply.body)
            text = json.dumps(reply.body).lower()
            for word in ("zeta-canary", "zeta-secret", e.health, "zeta health"):
                assert word not in text, (path, word)
        runs = [as_dict(r)["id"] for r in ok(await api("GET", "/sync-runs", token=alma))["items"]]  # type: ignore[union-attr]
        assert runs == [arun]
        # The administrator sees every run.
        every = [as_dict(r)["id"] for r in ok(await api("GET", "/sync-runs", token=admin))["items"]]  # type: ignore[union-attr]
        assert every == [arun, zrun]

    run(oidc(database), scenario, FakeIssuer([key]))
    # In the database: cairn_scoped with the scope of unit A reads no record, run or setting of unit B.
    with psycopg.connect(database) as conn:
        conn.execute(b"select rights.set_caller(array['product-owner'], 'sub-alma')")
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        keys = conn.execute(b"select external_key from recon.run_record").fetchall()
        assert keys == [("a1",)]
        assert conn.execute(b"select count(*) from recon.source_config").fetchone() == (0,)


# --- AC6: the database guards ----------------------------------------------------------------------------------------


def test_ac6_every_recon_table_has_row_level_security_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        tables = dict(
            conn.execute(
                b"select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                b"where n.nspname = 'recon' and c.relkind in ('r', 'p')"
            ).fetchall()
        )
        assert {"source", "source_config", "config_history", "run", "source_record", "run_record"} <= set(tables)
        assert all(tables.values()), tables
        readable = {
            r[0]
            for r in conn.execute(
                b"select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                b"where n.nspname = 'recon' and c.relkind = 'r' "
                b"and has_table_privilege('cairn_scoped', c.oid, 'select')"
            ).fetchall()
        }
        policies = {r[0] for r in conn.execute(b"select tablename from pg_policies where schemaname = 'recon'")}
        assert readable <= policies, readable - policies
        assert "config_history" not in readable
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'recon' and p.prosecdef"
        ).fetchall()
        assert definers == []
        views = conn.execute(
            b"select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'recon' and c.relkind in ('v', 'm') "
            b"and 'security_invoker=true' <> all (coalesce(c.reloptions, '{}'))"
        ).fetchall()
        assert views == []
        # Fail closed: cairn_scoped without a scope reads no run or record.
        conn.execute(b"set local role cairn_scoped")
        for table in ("recon.run", "recon.source_record", "recon.run_record", "recon.source_config"):
            assert conn.execute(f"select count(*) from {table}".encode()).fetchone() == (0,), table  # noqa: S608
        assert conn.execute(b"select count(*) from recon.source where code = 'manual'").fetchone() == (1,)


def test_ac6_the_manual_source_is_seeded_and_cannot_be_doubled(database: str) -> None:
    async def scenario(api: Api) -> None:
        manual = ok(await api("GET", "/sources/manual"))
        assert manual["kind"] == "manual" and manual["priority"] == 0 and manual["organization"] is None
        refused(
            await api(
                "POST",
                "/sources",
                body={"code": "manual2", "label": "x", "kind": "manual", "organization_id": None},
                headers=ACTOR,
            ),
            422,
        )

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error, match="only one source of edits by hand"):
        conn.execute(b"insert into recon.source (code, label, kind) values ('manual2', 'x', 'manual')")
