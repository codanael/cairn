"""Reconciliation, step 5: the explain panel of the item page (roadmap 4.2, part 2, migration 0036).

`GET /cis/{ci_id}/sources` lists the records of the sources linked to an item. Their raw payload is shown only to a
caller who may see the records of the source: a role that may write, inside the organization of the source (design
section 3.4). A role that only reads sees the records without their payload, also while the check of writes is off.
Unlock (`DELETE /cis/{ci_id}/claims/{attr}`) is refused to such a role, and the panel says it may not unlock.

The apply step is not run here: the claims and the records are written in SQL, as the apply step writes them.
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
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import build

ACTOR = {"X-Actor": "olga", "X-Change-Reason": "recon explain test"}
PAYLOAD_MARK = "payload-only-for-writers"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-explain-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_explain_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def user(key: TestKey, name: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=name, sub=f"sub-{name}"))


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def records(panel: dict[str, object]) -> dict[str, dict[str, object]]:
    found = panel["records"]
    assert isinstance(found, list)
    return {str(as_dict(r)["source"]): as_dict(r) for r in found}


def new_source(url: str, code: str, org: str) -> None:
    async def scenario(api: Api) -> None:
        body = {"code": code, "label": code.upper(), "kind": "push", "organization_id": org}
        ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)

    run(Settings(database_url=url), scenario)


def linked_record(url: str, source: str, ci: str, key: str) -> None:
    """A run of `source` and its record of item `ci`, as the apply step leaves them; a claim of its name too."""
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"insert into recon.run (source_id, state, run_as_roles, started_by) "
            b"select s.id, 'done', '{importer}', 'test' from recon.source s where s.code = %s returning id",
            (source,),
        ).fetchone()
        assert row is not None
        payload = json.dumps({"hostname": key, "note": PAYLOAD_MARK})
        conn.execute(
            b"insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash, "
            b"first_seen_run, last_seen_run, last_changed_run, status, ci_id, matched_by) "
            b"select s.id, 'host', %s, %s::jsonb, sha256(%s::bytea), %s, %s, %s, 'matched', %s, 'hostname' "
            b"from recon.source s where s.code = %s",
            (key, payload, payload.encode(), row[0], row[0], row[0], ci, source),
        )
        conn.execute(
            b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value, observed_at, run_id) "
            b"select %s, 'attr:note', s.id, %s::jsonb, now(), %s from recon.source s where s.code = %s",
            (ci, json.dumps(key), row[0], source),
        )


def test_a_reader_sees_the_records_but_not_their_payload(database: str, key: TestKey) -> None:
    e = build(database, isolated=False)
    new_source(database, "retail-feed", e.retail)
    linked_record(database, "retail-feed", e.alpha_app, "rec-alpha")
    alma = user(key, "alma", "product-owner")  # writes Alpha Retail
    rita = user(key, "rita", "rssi")  # only reads
    nora = user(key, "nora", "risk-manager", "it-manager")  # only reads, two roles

    async def scenario(api: Api) -> None:
        mine = records(ok(await api("GET", f"/cis/{e.alpha_app}/sources", token=alma)))["retail-feed"]
        assert as_dict(mine["payload"])["note"] == PAYLOAD_MARK
        assert mine["key"] == "rec-alpha" and mine["matched_by"] == "hostname"

        for token in (rita, nora):
            panel = ok(await api("GET", f"/cis/{e.alpha_app}/sources", token=token))
            assert panel["may_unlock"] is False
            seen = records(panel)["retail-feed"]
            # The record is listed, without its payload.
            assert seen["key"] == "rec-alpha" and seen["status"] == "matched" and seen["payload"] is None
            assert PAYLOAD_MARK not in json.dumps(panel)

        # A read-only role may not unlock: 403, and the claim stays.
        ok(await api("PATCH", f"/cis/{e.alpha_app}", body={"criticality": "high"}, token=alma))
        refused = await api("DELETE", f"/cis/{e.alpha_app}/claims/criticality", token=rita)
        assert refused.status == 403, (refused.status, refused.body)
        panel = ok(await api("GET", f"/cis/{e.alpha_app}/sources", token=alma))
        fields = {str(as_dict(f)["field"]): as_dict(f) for f in panel["fields"]}  # type: ignore[union-attr]
        assert fields["criticality"]["set_by_hand"] is not None

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_payload_follows_the_write_scope(database: str, key: TestKey) -> None:
    e = build(database, isolated=False)
    new_source(database, "retail-feed", e.retail)
    new_source(database, "health-feed", e.health)
    linked_record(database, "retail-feed", e.alpha_app, "rec-retail")
    linked_record(database, "health-feed", e.alpha_app, "rec-health")
    alma = user(key, "alma", "product-owner")  # write grant on Alpha Retail only
    ada = user(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        # The check of writes on, reading by organization off: alma sees both records, the payload of hers only.
        ok(await api("PUT", "/write-scope", body={"checked": True}, token=ada))
        both = records(ok(await api("GET", f"/cis/{e.alpha_app}/sources", token=alma)))
        assert as_dict(both["retail-feed"]["payload"])["hostname"] == "rec-retail"
        assert both["health-feed"]["key"] == "rec-health" and both["health-feed"]["payload"] is None

        # Reading by organization on: the record of the other unit's source is not listed at all.
        ok(await api("PUT", "/read-scope", body={"checked": True}, token=ada))
        scoped = records(ok(await api("GET", f"/cis/{e.alpha_app}/sources", token=alma)))
        assert set(scoped) == {"retail-feed"}
        assert as_dict(scoped["retail-feed"]["payload"])["hostname"] == "rec-retail"

    async def open_calls(api: Api) -> None:
        # Sign-in off: every record with its payload.
        found = records(ok(await api("GET", f"/cis/{e.alpha_app}/sources")))
        assert found["health-feed"]["payload"] is not None and found["retail-feed"]["payload"] is not None

    run(Settings(database_url=database), open_calls)
    run(oidc(database), scenario, FakeIssuer([key]))
