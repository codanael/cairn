"""Reconciliation, step 2: mapping, identification and the plan (roadmap 4.1, part 2, ADR 0029, migration 0033).

A completed run gets the job `recon.run`. The job maps the records, finds their items and plans the actions, as the
source (its roles and subject), and stops at `planned`: nothing is written to items.

- A record matches by serial number (global), by host name inside its organization; the link is used again on the
  next run (sticky).
- Two candidates give `ambiguous` and nothing is planned for the record; two records on one item too. A person decides
  in the review queue, and the next run follows the decision.
- A matched item of another class branch is a conflict.
- The owner of a new item comes from an owner rule, else from the source; an item that exists keeps its owner unless
  the rule says `move`.
- With reading by organization on, a source does not match an item it cannot read, and a unit user reads no plan or
  record of another unit.
- Mappings and rules: only administrators change them; each change is in the history.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg_pool import AsyncConnectionPool

import cairn.recon.jobs  # noqa: F401  (registers the job kinds of the recon module)
from cairn import migrate
from cairn.config import Settings
from cairn.jobs import worker
from cairn.jobs.api import REGISTRY
from cairn.telemetry import Telemetry
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon match test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-match-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_match_{time.monotonic_ns()}"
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


async def process(url: str) -> int:
    """Run the queued jobs with a worker, as `python -m cairn.jobs.worker` would; return how many ran."""
    telemetry = Telemetry.create(Settings(database_url=url))
    ran = 0
    try:
        async with AsyncConnectionPool(url, min_size=1, max_size=4, open=False) as pool:
            w = worker.Worker(pool, telemetry, REGISTRY, "recon-test-worker")
            while await w.run_once():
                ran += 1
    finally:
        telemetry.shutdown()
    return ran


async def new_org(api: Api, name: str, token: str | None = None) -> str:
    reply = await api("POST", "/organizations", body={"name": name}, headers=ACTOR, token=token)
    return str(ok(reply, 201)["id"])


async def new_ci(api: Api, cls: str, name: str, org: str, token: str | None = None, **identifiers: str) -> str:
    body: dict[str, object] = {
        "class": cls,
        "name": name,
        "organization_id": org,
        "lifecycle": "active",
        "identifiers": [{"kind": k, "value": v} for k, v in identifiers.items()],
    }
    return str(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=token), 201)["id"])


async def send(
    api: Api, code: str, records: list[dict[str, object]], token: str | None = None, **run_body: object
) -> int:
    """Open a run of source `code`, send `records` (`{type, key, payload}`) and complete it; return the run id."""
    headers = None if token else ACTOR
    rid = int(
        str(ok(await api("POST", f"/sources/{code}/runs", body=run_body, headers=headers, token=token), 201)["id"])
    )
    ok(
        await api(
            "POST", f"/sources/{code}/runs/{rid}/records", body={"records": records}, headers=headers, token=token
        )
    )
    counts: dict[str, int] = {}
    for r in records:
        counts[str(r["type"])] = counts.get(str(r["type"]), 0) + 1
    done = ok(
        await api("POST", f"/sources/{code}/runs/{rid}/complete", body={"counts": counts}, headers=headers, token=token)
    )
    assert done["state"] == "loaded"
    return rid


async def items(api: Api, rid: int, token: str | None = None) -> dict[str, dict[str, object]]:
    """The plan of run `rid`, by record key."""
    page = ok(await api("GET", f"/sync-runs/items?run_id={rid}&limit=500", token=token))
    return {str(as_dict(i)["key"]): as_dict(i) for i in page["items"]}  # type: ignore[union-attr]


async def get_run(api: Api, rid: int, token: str | None = None) -> dict[str, object]:
    page = ok(await api("GET", f"/sync-runs?run_id={rid}", token=token))
    return as_dict(page["items"][0])  # type: ignore[index]


def item_id(entry: dict[str, object]) -> str | None:
    item = entry["item"]
    return None if item is None else str(as_dict(item)["id"])


def rec(key: str, payload: dict[str, object], kind: str = "host") -> dict[str, object]:
    return {"type": kind, "key": key, "payload": payload}


async def allow_create(api: Api, code: str, *types: str, token: str | None = None) -> None:
    """Records of `types` keep Cairn's field names (an `identity` row) and may create items: without rows they may
    not."""
    rows = [{"record_type": t, "target": "identity", "may_create": True} for t in types]
    ok(await api("PUT", f"/sources/{code}/mapping", body={"rows": rows}, headers=ACTOR, token=token))


# --- AC1: serial number, host name in the organization, sticky link ------------------------------------------------


def test_ac1_match_by_serial_by_host_name_in_the_organization_and_sticky_on_the_next_run(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        retail = await new_org(api, "Retail")
        ok(await api("POST", "/sources", body={"code": "vc", "label": "VC", "kind": "push", "organization_id": it},
                     headers=ACTOR), 201)  # fmt: skip
        srv_a = await new_ci(api, "server", "srv-a", it, serial_number="SN-1")
        await new_ci(api, "server", "web01-retail", retail, hostname="web01.example")
        srv_c = await new_ci(api, "server", "web01-it", it, hostname="web01.example")
        app = await new_ci(api, "application", "Billing", it)
        await allow_create(api, "vc", "host", "app")
        before = scalar(database, "select count(*) from cmdb.ci_history")

        rid = await send(
            api,
            "vc",
            [
                rec("r1", {"class": "server", "name": "srv-a-renamed", "identifiers": {"serial_number": " sn-1 "}}),
                rec("r2", {"class": "server", "name": "web01-it", "identifiers": {"hostname": "WEB01.example."}}),
                rec("r3", {"class": "server", "name": "srv-new", "identifiers": {"serial_number": "SN-9"}}),
                rec("r4", {"class": "application", "name": "BILLING"}, "app"),
            ],
        )
        job = scalar(database, "select payload from jobs.job where kind = 'recon.run' order by id desc limit 1")
        assert job == {"run_id": rid}
        assert await process(database) == 1
        done = await get_run(api, rid)
        assert done["state"] == "planned"
        counts = as_dict(done["counts"])
        assert counts["create"] == 1 and counts["update"] == 2 and counts["unchanged"] == 1
        assert counts["records"] == 4 and counts["processed"] == 4

        plan = await items(api, rid)
        assert item_id(plan["r1"]) == srv_a and plan["r1"]["matched_by"] == "serial_number"
        assert plan["r1"]["action"] == "update"
        assert plan["r1"]["changes"] == {"name": ["srv-a", "srv-a-renamed"]}
        # Host name: only inside the organization of the record (the source's own, IT).
        assert item_id(plan["r2"]) == srv_c and plan["r2"]["matched_by"] == "hostname"
        assert plan["r2"]["action"] == "unchanged" and plan["r2"]["changes"] == {}
        assert plan["r3"]["action"] == "create" and plan["r3"]["item"] is None
        assert as_dict(plan["r3"]["organization"])["id"] == it
        # Every other class: class and name in the organization (without case); the name the record gives differs.
        assert item_id(plan["r4"]) == app and plan["r4"]["matched_by"] == "name"
        assert plan["r4"]["changes"] == {"name": ["Billing", "BILLING"]}
        # Nothing was written to items.
        assert scalar(database, "select count(*) from cmdb.ci_history") == before
        assert scalar(database, "select name from cmdb.ci where id = %s", srv_a) == "srv-a"
        assert scalar(database, "select count(*) from cmdb.ci where name = 'srv-new'") == 0
        # The job result holds numbers only.
        result = as_dict(scalar(database, "select result from jobs.job where kind = 'recon.run'"))
        assert result["run_id"] == rid and result["state"] == "planned"

        # A planned run blocks the next one until it is cancelled (step 4 applies it).
        refused(await api("POST", "/sources/vc/runs", body={}, headers=ACTOR), 422, "planned")
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", headers=ACTOR))

        # Next run: r1 loses its serial number (changed). The run before was cancelled: its plan was never applied,
        # so every record is processed again. r1 keeps its item: the link of the run before.
        rid2 = await send(
            api,
            "vc",
            [
                rec("r1", {"class": "server", "name": "srv-a-renamed"}),
                rec("r2", {"class": "server", "name": "web01-it", "identifiers": {"hostname": "WEB01.example."}}),
                rec("r3", {"class": "server", "name": "srv-new", "identifiers": {"serial_number": "SN-9"}}),
                rec("r4", {"class": "application", "name": "BILLING"}, "app"),
            ],
        )
        await process(database)
        plan2 = await items(api, rid2)
        assert set(plan2) == {"r1", "r2", "r3", "r4"}
        assert item_id(plan2["r1"]) == srv_a and plan2["r1"]["matched_by"] == "sticky"
        assert plan2["r4"]["action"] == "update"
        counts2 = as_dict((await get_run(api, rid2))["counts"])
        assert counts2["unchanged"] == 1 and counts2["create"] == 1 and counts2["processed"] == 4
        # The record keeps the rule that first matched it.
        assert scalar(database, "select matched_by from recon.source_record where external_key = 'r1'") == (
            "serial_number"
        )

    run(open_mode(database), scenario)


# --- AC2: ambiguous, two records on one item, and the review queue -------------------------------------------------


def test_ac2_two_candidates_are_ambiguous_and_a_person_decides(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        ok(await api("POST", "/sources", body={"code": "vc", "label": "VC", "kind": "push", "organization_id": it},
                     headers=ACTOR), 201)  # fmt: skip
        one = await new_ci(api, "server", "twin-1", it, hostname="twin.example")
        two = await new_ci(api, "server", "twin-2", it, hostname="twin.example")
        solo = await new_ci(api, "server", "solo", it, serial_number="SOLO")
        rid = await send(
            api,
            "vc",
            [
                rec("t", {"class": "server", "name": "twin", "identifiers": {"hostname": "twin.example"}}),
                rec("s1", {"class": "server", "name": "solo", "identifiers": {"serial_number": "SOLO"}}),
                rec("s2", {"class": "server", "name": "solo-bis", "identifiers": {"serial_number": "solo"}}),
            ],
        )
        await process(database)
        plan = await items(api, rid)
        assert plan["t"]["action"] == "review" and plan["t"]["status"] == "ambiguous" and plan["t"]["item"] is None
        assert {str(as_dict(c)["id"]) for c in plan["t"]["candidates"]} == {one, two}  # type: ignore[union-attr]
        assert "2 items match" in str(plan["t"]["note"])
        for k in ("s1", "s2"):
            assert plan[k]["action"] == "review" and plan[k]["status"] == "ambiguous"
            assert "another record of this source" in str(plan[k]["note"])
        counts = as_dict((await get_run(api, rid))["counts"])
        assert counts["review"] == 3 and counts["create"] == 0 and counts["update"] == 0

        # The review queue lists them, with their candidates.
        queue = ok(await api("GET", "/sync-review?source=vc"))
        listed = {as_dict(r)["key"]: as_dict(r) for r in queue["items"]}  # type: ignore[union-attr]
        assert set(listed) == {"t", "s1", "s2"}
        assert len(listed["t"]["candidates"]) == 2  # type: ignore[arg-type]
        assert as_dict(listed["t"]["payload"])["name"] == "twin"
        assert ok(await api("GET", "/sync-review?status=conflict"))["items"] == []

        # A person links t to twin-2, and says s2 is a new item.
        decided = ok(
            await api("POST", f"/sync-review/{listed['t']['id']}/decide",
                      body={"decision": "link", "ci_id": two}, headers=ACTOR)
        )  # fmt: skip
        assert decided["decision"] == "link" and decided["decided_by"] == "ada"
        ok(await api("POST", f"/sync-review/{listed['s2']['id']}/decide", body={"decision": "create"}, headers=ACTOR))
        refused(await api("POST", f"/sync-review/{listed['s1']['id']}/decide", body={"decision": "link"},
                          headers=ACTOR), 422)  # fmt: skip
        refused(await api("POST", "/sync-review/999999/decide", body={"decision": "ignore"}, headers=ACTOR), 404)
        refused(
            await api("POST", f"/sync-review/{listed['s1']['id']}/decide",
                      body={"decision": "link", "ci_id": "019b0000-0000-7000-8000-000000000000"}, headers=ACTOR),
            422, "does not exist",
        )  # fmt: skip

        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", headers=ACTOR))
        rid2 = await send(
            api,
            "vc",
            [
                rec("t", {"class": "server", "name": "twin", "identifiers": {"hostname": "twin.example"}}),
                rec("s1", {"class": "server", "name": "solo", "identifiers": {"serial_number": "SOLO"}}),
                rec("s2", {"class": "server", "name": "solo-bis", "identifiers": {"serial_number": "solo"}}),
            ],
        )
        await process(database)
        plan2 = await items(api, rid2)
        assert item_id(plan2["t"]) == two and plan2["t"]["matched_by"] == "decision"
        assert plan2["s2"]["action"] == "create" and plan2["s2"]["matched_by"] == "decision"
        assert item_id(plan2["s1"]) == solo and plan2["s1"]["action"] == "unchanged"
        assert ok(await api("GET", "/sync-review?source=vc"))["items"] == []

    run(open_mode(database), scenario)


# --- AC3: a class conflict -----------------------------------------------------------------------------------------


def test_ac3_a_match_of_another_class_branch_is_a_conflict(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        ok(await api("POST", "/sources", body={"code": "vc", "label": "VC", "kind": "push", "organization_id": it},
                     headers=ACTOR), 201)  # fmt: skip
        server = await new_ci(api, "server", "box", it, serial_number="BOX-1")
        rid = await send(
            api,
            "vc",
            [
                rec("vm", {"class": "virtual_machine", "name": "box", "identifiers": {"serial_number": "BOX-1"}}),
                rec("bad", {"class": "kiosk", "name": "x"}),
                rec("nameless", {"class": "server", "identifiers": {"mac_address": "zz"}}),
            ],
        )
        await process(database)
        plan = await items(api, rid)
        assert plan["vm"]["status"] == "conflict" and plan["vm"]["action"] == "review" and plan["vm"]["item"] is None
        assert [as_dict(c)["id"] for c in plan["vm"]["candidates"]] == [server]  # type: ignore[union-attr]
        assert "class Server" in str(plan["vm"]["note"]) and "Virtual machine" in str(plan["vm"]["note"])
        assert plan["bad"]["action"] == "error" and 'unknown class "kiosk"' in str(plan["bad"]["messages"])
        assert plan["nameless"]["action"] == "error"
        assert "MAC address" in str(plan["nameless"]["messages"])
        queue = ok(await api("GET", "/sync-review?status=conflict"))
        assert [as_dict(r)["key"] for r in queue["items"]] == ["vm"]  # type: ignore[union-attr]

    run(open_mode(database), scenario)


# --- AC4: the owner of a new item ----------------------------------------------------------------------------------


def test_ac4_the_owner_comes_from_a_rule_else_from_the_source(database: str, key: TestKey) -> None:
    admin = user(key, "ada", "admin")
    pete = user(key, "pete", "importer")

    async def scenario(api: Api) -> None:
        group = await new_org(api, "Group", admin)
        retail = str(
            ok(await api("POST", "/organizations", body={"name": "Retail", "parent_id": group}, headers=ACTOR,
                         token=admin), 201)["id"]
        )  # fmt: skip
        it = await new_org(api, "IT", admin)
        ok(await api("POST", "/sources", body={"code": "vc", "label": "VC", "kind": "push", "organization_id": it},
                     token=admin), 201)  # fmt: skip
        rules = {
            "rules": [
                {"from_field": "folder", "match": "prefix", "value": "/DC1/vm/Retail", "organization_id": retail},
                {"from_field": "meta.org", "match": "org_path"},
            ]
        }
        refused(await api("PUT", "/sources/vc/owner-rules", body=rules, token=pete), 403)
        saved = ok(await api("PUT", "/sources/vc/owner-rules", body=rules, token=admin))
        assert [as_dict(r)["match"] for r in saved["rules"]] == ["prefix", "org_path"]  # type: ignore[union-attr]
        assert as_dict(as_dict(saved["rules"][0])["organization"])["name"] == "Retail"  # type: ignore[index]
        refused(
            await api("PUT", "/sources/vc/owner-rules", token=admin,
                      body={"rules": [{"from_field": "f", "match": "org_path", "value": "x"}]}),
            422,
        )  # fmt: skip
        history = ok_list(await api("GET", "/sources/vc/history", token=admin))
        assert "owner_rules" in json.dumps(history)

        kept = await new_ci(api, "server", "kept", it, admin, serial_number="KEEP")
        rid = await send(
            api,
            "vc",
            [
                rec("a", {"class": "server", "name": "a", "folder": "/DC1/vm/Retail/web"}),
                rec("b", {"class": "server", "name": "b", "folder": "/DC1/vm/Other"}),
                rec("c", {"class": "server", "name": "c", "meta": {"org": "Group / Retail"}}),
                rec("d", {"class": "server", "name": "d", "meta": {"org": "Nowhere"}}),
                rec("e", {"class": "server", "name": "kept", "identifiers": {"serial_number": "KEEP"},
                          "folder": "/DC1/vm/Retail/x"}),
            ],
            token=admin,
        )  # fmt: skip
        await process(database)
        plan = await items(api, rid, admin)
        assert as_dict(plan["a"]["organization"])["id"] == retail
        assert as_dict(plan["b"]["organization"])["id"] == it
        assert as_dict(plan["c"]["organization"])["id"] == retail
        assert plan["d"]["action"] == "error" and 'unknown organization "Nowhere"' in str(plan["d"]["messages"])
        # An item that exists keeps its owner (rule `keep`), and the plan says so.
        assert item_id(plan["e"]) == kept and plan["e"]["action"] == "unchanged"
        assert "keeps its owner" in str(plan["e"]["note"])
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", token=admin))

        # With `move`, the source would change the owner.
        rules["rules"][0]["on_existing"] = "move"
        ok(await api("PUT", "/sources/vc/owner-rules", body=rules, token=admin))
        rid2 = await send(
            api,
            "vc",
            [rec("e", {"class": "server", "name": "kept", "identifiers": {"serial_number": "KEEP"},
                       "folder": "/DC1/vm/Retail/y"})],
            token=admin,
        )  # fmt: skip
        await process(database)
        plan2 = await items(api, rid2, admin)
        assert plan2["e"]["action"] == "update" and plan2["e"]["changes"] == {"organization": [it, retail]}

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC5: a scoped source, a unit user ------------------------------------------------------------------------------


def test_ac5_a_scoped_source_does_not_match_an_item_it_cannot_read(database: str, key: TestKey) -> None:
    e = build(database)
    admin = user(key, "ada", "admin")
    alma = user(key, "alma", "product-owner")
    feeder = machine(key, "retail-feeder", "importer")
    zelda = user(key, "zelda", "importer")

    async def ids(api: Api) -> None:
        # Identifiers on an item of each unit (open mode: a trusted caller).
        for ci, value in ((e.zeta_app, "uid-zeta"), (e.alpha_app, "uid-alpha")):
            body = {"kind": "cloud_resource_id", "value": value}
            ok(await api("POST", f"/cis/{ci}/identifiers", body=body, headers=ACTOR), 201)

    run(open_mode(database), ids)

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
        ok(
            await api(
                "POST",
                "/sources",
                token=admin,
                body={
                    "code": "alpha-src",
                    "label": "Alpha",
                    "kind": "push",
                    "organization_id": e.retail,
                    "subject": "sub-retail-feeder",
                },
            ),
            201,
        )
        await allow_create(api, "alpha-src", "app", token=admin)
        ok(await api("POST", "/sources", token=admin,
                     body={"code": "zeta-src", "label": "Zeta", "kind": "push", "organization_id": e.health,
                           "subject": "sub-zelda"}), 201)  # fmt: skip
        rid = await send(
            api,
            "alpha-src",
            [
                rec("hidden", {"class": "application", "name": "lookalike",
                               "identifiers": {"cloud_resource_id": "uid-zeta"}}, "app"),
                rec("mine", {"class": "application", "name": "x", "identifiers": {"cloud_resource_id": "uid-alpha"}},
                    "app"),
            ],
            token=feeder,
        )  # fmt: skip
        # Unit B: a record whose name and key are canaries.
        zrid = await send(
            api, "zeta-src", [rec("zeta-secret", {"class": "application", "name": "zeta-canary"}, "app")], token=zelda
        )
        assert await process(database) == 2
        plan = await items(api, rid, feeder)
        assert plan["hidden"]["item"] is None and plan["hidden"]["candidates"] == []
        assert plan["hidden"]["action"] == "create"
        assert item_id(plan["mine"]) == e.alpha_app
        with psycopg.connect(database) as conn:
            row = conn.execute(
                b"select i.ci_id, i.status from recon.run_item i join recon.source_record x on x.id = i.record_id "
                b"where i.run_id = %s and x.external_key = 'hidden'",
                (rid,),
            ).fetchone()
        assert row == (None, "new")
        assert (await get_run(api, zrid, admin))["state"] == "planned"

        # alma (unit A) reads the plan of her unit, and nothing of unit B.
        assert set(await items(api, rid, alma)) == {"hidden", "mine"}
        refused(await api("GET", f"/sync-runs/items?run_id={zrid}", token=alma), 404)
        for path in ("/sync-review", "/sync-review?source=zeta-src", f"/sync-runs/items?run_id={zrid}"):
            text = json.dumps((await api("GET", path, token=alma)).body).lower()
            for word in ("zeta-canary", "zeta-secret", e.health, "zeta health", e.zeta_app):
                assert word not in text, (path, word)
        zrecord = scalar(database, "select id from recon.source_record where external_key = 'zeta-secret'")
        refused(await api("POST", f"/sync-review/{zrecord}/decide", body={"decision": "ignore"}, token=alma), 404)
        # A product owner decides nothing, even of her own unit.
        mine = scalar(database, "select id from recon.source_record where external_key = 'hidden'")
        refused(await api("POST", f"/sync-review/{mine}/decide", body={"decision": "ignore"}, token=alma), 403)

        # A run whose identity has no grant cannot read its own run: the run fails and says why.
        ok(await api("POST", f"/sources/alpha-src/runs/{rid}/abort", token=feeder))
        rid3 = await send(api, "alpha-src", [rec("mine", {"class": "application", "name": "y"}, "app")], token=feeder)
        with psycopg.connect(database) as conn:
            conn.execute(b"update recon.run set run_as_subject = 'sub-nobody' where id = %s", (rid3,))
        await process(database)
        failed = await get_run(api, rid3, admin)
        assert failed["state"] == "failed" and "write access" in str(failed["message"])

    run(oidc(database), scenario, FakeIssuer([key]))


# --- Mapping and identification rules ------------------------------------------------------------------------------


def test_a_mapping_turns_fields_into_an_item_and_only_administrators_change_it(database: str, key: TestKey) -> None:
    admin = user(key, "ada", "admin")
    pete = user(key, "pete", "importer")

    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT", admin)
        ok(await api("POST", "/sources", body={"code": "vc", "label": "VC", "kind": "push", "organization_id": it},
                     token=admin), 201)  # fmt: skip
        empty = ok(await api("GET", "/sources/vc/mapping", token=pete))
        assert empty == {"source": "vc", "version": None, "rows": []}
        rows = [
            {"record_type": "vm", "target": "name", "from_field": "guest.hostName", "transform": "lower",
             "class_code": "virtual_machine", "may_create": True},
            {"record_type": "vm", "target": "lifecycle", "from_field": "power", "transform": "map",
             "transform_arg": {"poweredOn": "active", "*": "planned"}},
            {"record_type": "vm", "target": "attr:cpu_count", "from_field": "hw.cpus"},
            {"record_type": "vm", "target": "identifier:smbios_uuid", "from_field": "bios"},
            {"record_type": "vm", "target": "identifier:hostname", "from_field": "guest.hostName"},
        ]  # fmt: skip
        refused(await api("PUT", "/sources/vc/mapping", body={"rows": rows}, token=pete), 403)
        saved = ok(await api("PUT", "/sources/vc/mapping", body={"rows": rows}, token=admin, headers=ACTOR))
        version = saved["version"]
        assert isinstance(version, int) and len(saved["rows"]) == 5  # type: ignore[arg-type]
        # The same rows again change nothing; an old version gets 409.
        same = ok(await api("PUT", "/sources/vc/mapping", body={"rows": rows, "version": version}, token=admin))
        assert same["version"] == version
        refused(await api("PUT", "/sources/vc/mapping", body={"rows": rows[:1], "version": version + 99}, token=admin),
                409)  # fmt: skip
        bad = [{"record_type": "vm", "target": "attr:no_such_attr", "from_field": "x"}]
        refused(await api("PUT", "/sources/vc/mapping", body={"rows": bad}, token=admin), 422, "no_such_attr")
        bad = [{"record_type": "vm", "target": "identifier:nope", "from_field": "x"}]
        refused(await api("PUT", "/sources/vc/mapping", body={"rows": bad}, token=admin), 422, "nope")
        bad = [{"record_type": "vm", "target": "name", "transform": "map", "from_field": "x"}]
        refused(await api("PUT", "/sources/vc/mapping", body={"rows": bad}, token=admin), 422)
        changes = [as_dict(h) for h in ok_list(await api("GET", "/sources/vc/history", token=admin))]
        assert [h["kind"] for h in changes].count("mapping") == 1

        rid = await send(
            api,
            "vc",
            [
                rec("vm-1", {"guest": {"hostName": "Web7.Example"}, "power": "poweredOn", "hw": {"cpus": "4"},
                             "bios": "4C4C4544-0001"}, "vm"),
                rec("vm-2", {"guest": {"hostName": "db9"}, "power": "suspended", "hw": {"cpus": "four"}}, "vm"),
            ],
            token=admin,
        )  # fmt: skip
        await process(database)
        plan = await items(api, rid, admin)
        one = plan["vm-1"]
        assert one["action"] == "create" and one["class_code"] == "virtual_machine" and one["name"] == "web7.example"
        with psycopg.connect(database) as conn:
            row = conn.execute(
                b"select lifecycle, attrs, identifiers from recon.run_item i "
                b"join recon.source_record x on x.id = i.record_id where x.external_key = 'vm-1'"
            ).fetchone()
        assert row is not None
        assert row[0] == "active" and row[1] == {"cpu_count": 4}
        assert {"kind": "smbios_uuid", "value": "4C4C4544-0001", "normalized": "4c4c4544-0001"} in row[2]
        # A value of the wrong type is an error of the record, named in plain words.
        assert plan["vm-2"]["action"] == "error" and "CPU count" in str(plan["vm-2"]["messages"])
        # A new mapping: the next run maps every record again, also one that did not change.
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", token=admin))
        rows[0]["transform"] = "upper"
        ok(await api("PUT", "/sources/vc/mapping", body={"rows": rows}, token=admin))
        rid2 = await send(
            api,
            "vc",
            [rec("vm-1", {"guest": {"hostName": "Web7.Example"}, "power": "poweredOn", "hw": {"cpus": "4"},
                          "bios": "4C4C4544-0001"}, "vm")],
            token=admin,
        )  # fmt: skip
        await process(database)
        assert (await items(api, rid2, admin))["vm-1"]["name"] == "WEB7.EXAMPLE"

    run(oidc(database), scenario, FakeIssuer([key]))


def test_identification_rules_are_data_and_the_nearest_class_with_rules_wins(database: str, key: TestKey) -> None:
    admin = user(key, "ada", "admin")
    pete = user(key, "pete", "importer")

    async def scenario(api: Api) -> None:
        seed = [as_dict(r) for r in (await api("GET", "/identification-rules", token=pete)).body]  # type: ignore[union-attr]
        host = [(r["priority"], r["kinds"], r["scope"]) for r in seed if r["class_code"] == "host"]
        assert host == [(1, ["serial_number"], "global"), (2, ["smbios_uuid"], "global"),
                        (3, ["hostname"], "organization")]  # fmt: skip
        assert not any("mac_address" in r["kinds"] for r in seed)  # type: ignore[operator]
        servers = {"rules": [{"kinds": ["asset_tag", "name"], "scope": "organization"}]}
        refused(await api("PUT", "/identification-rules/server", body=servers, token=pete), 403)
        refused(await api("PUT", "/identification-rules/server", token=admin,
                          body={"rules": [{"kinds": ["nope"], "scope": "global"}]}), 422, "nope")  # fmt: skip
        refused(await api("PUT", "/identification-rules/kiosk", body=servers, token=admin), 404)
        after = [as_dict(r) for r in ok_list(await api("PUT", "/identification-rules/server", body=servers,
                                                       token=admin, headers=ACTOR))]  # fmt: skip
        assert [(r["class_code"], r["kinds"]) for r in after if r["class_code"] == "server"] == [
            ("server", ["asset_tag", "name"])
        ]
        assert scalar(database, "select count(*) from recon.config_history where kind = 'ident_rules'") == 1

        it = await new_org(api, "IT", admin)
        ok(await api("POST", "/sources", body={"code": "vc", "label": "VC", "kind": "push", "organization_id": it},
                     token=admin), 201)  # fmt: skip
        tagged = await new_ci(api, "server", "tagged", it, admin, asset_tag="T-1", serial_number="S-1")
        vm = await new_ci(api, "virtual_machine", "guest", it, admin, serial_number="S-2")
        rid = await send(
            api,
            "vc",
            [
                # Servers: the rule of class server only (asset tag and name); the serial number is not used.
                rec("s-serial", {"class": "server", "name": "other", "identifiers": {"serial_number": "S-1"}}),
                rec("s-tag", {"class": "server", "name": "TAGGED", "identifiers": {"asset_tag": "t-1"}}),
                rec("s-tag-other-name", {"class": "server", "name": "x", "identifiers": {"asset_tag": "T-1"}}),
                # Virtual machines still use the rules of host.
                rec("v", {"class": "virtual_machine", "name": "g", "identifiers": {"serial_number": "S-2"}}),
            ],
            token=admin,
        )
        await process(database)
        plan = await items(api, rid, admin)
        assert plan["s-serial"]["item"] is None
        assert item_id(plan["s-tag"]) == tagged and plan["s-tag"]["matched_by"] == "asset_tag+name"
        assert plan["s-tag-other-name"]["item"] is None
        assert item_id(plan["v"]) == vm
        # An empty list gives the class back the rules of the class above.
        ok_list(await api("PUT", "/identification-rules/server", body={"rules": []}, token=admin))
        rules = [as_dict(r) for r in (await api("GET", "/identification-rules", token=admin)).body]  # type: ignore[union-attr]
        assert not any(r["class_code"] == "server" for r in rules)

    run(oidc(database), scenario, FakeIssuer([key]))


def ok_list(reply: Answer) -> list[object]:
    assert reply.status == 200, (reply.status, reply.body)
    assert isinstance(reply.body, list)
    return reply.body


# --- The database guards -------------------------------------------------------------------------------------------


def test_new_recon_tables_have_row_level_security_and_jobs_stay_unreadable(database: str) -> None:
    with psycopg.connect(database) as conn:
        tables = dict(
            conn.execute(
                b"select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                b"where n.nspname = 'recon' and c.relkind in ('r', 'p')"
            ).fetchall()
        )
        assert {"source_mapping", "org_rule", "ident_rule", "run_item"} <= set(tables)
        assert all(tables.values()), tables
        policies = {r[0] for r in conn.execute(b"select tablename from pg_policies where schemaname = 'recon'")}
        assert {"source_mapping", "org_rule", "ident_rule", "run_item"} <= policies
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'recon' and p.prosecdef"
        ).fetchall()
        assert definers == []
        # cairn_scoped adds a job (complete_run) but reads none.
        readable = conn.execute(
            b"select count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'jobs' and c.relkind = 'r' and has_table_privilege('cairn_scoped', c.oid, 'select')"
        ).fetchone()
        assert readable == (0,)
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from recon.run_item").fetchone() == (0,)
        assert conn.execute(b"select count(*) from recon.ident_rule").fetchone() == (6,)


def test_the_work_rows_of_old_runs_are_deleted_by_a_daily_job(database: str) -> None:
    async def scenario(api: Api) -> int:
        it = await new_org(api, "IT")
        ok(await api("POST", "/sources", body={"code": "vc", "label": "VC", "kind": "push", "organization_id": it},
                     headers=ACTOR), 201)  # fmt: skip
        rid = await send(api, "vc", [rec("a", {"class": "server", "name": "a"})])
        await process(database)
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", headers=ACTOR))
        return rid

    rid = run(open_mode(database), scenario)
    assert scalar(database, "select count(*) from recon.run_item where run_id = %s", rid) == 1
    assert scalar(database, "select kind from jobs.job_schedule where name = 'recon_cleanup_items'") == (
        "recon.cleanup_items"
    )
    with psycopg.connect(database) as conn:
        conn.execute(
            b"insert into jobs.job (kind, payload, created_by) "
            b"select kind, payload, 'test' from jobs.job_schedule where name = 'recon_cleanup_items'"
        )

    async def clean() -> int:
        return await process(database)

    assert asyncio.run(clean()) == 1
    assert scalar(database, "select count(*) from recon.run_item where run_id = %s", rid) == 1  # ended just now
    with psycopg.connect(database) as conn:
        conn.execute(b"update recon.run set ended_at = now() - interval '31 days' where id = %s", (rid,))
        conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('recon.cleanup_items', '{}', 'test')")
    assert asyncio.run(clean()) == 1
    assert scalar(database, "select count(*) from recon.run_item where run_id = %s", rid) == 0
    assert scalar(database, "select result from jobs.job order by id desc limit 1") == {"deleted": 1}


# --- Review of the first version: fixes ------------------------------------------------------------------------------


def applied(url: str, rid: int) -> None:
    """Mark run `rid` as applied (step 4 does it, it does not exist yet)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"update recon.run set state = 'done', ended_at = now() where id = %s", (rid,))


async def new_source(api: Api, org: str, token: str | None = None) -> None:
    body = {"code": "vc", "label": "VC", "kind": "push", "organization_id": org}
    ok(await api("POST", "/sources", body=body, headers=ACTOR, token=token), 201)


def test_two_records_of_one_source_on_one_item_over_two_runs_are_ambiguous(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        srv = await new_ci(api, "server", "srv", it, serial_number="SN-1")
        rid = await send(
            api, "vc", [rec("a", {"class": "server", "name": "srv", "identifiers": {"serial_number": "SN-1"}})]
        )
        await process(database)
        assert item_id((await items(api, rid))["a"]) == srv
        applied(database, rid)

        # Next run: `a` is the same and its run was applied (not processed again); `b` is new and has the same serial.
        rid2 = await send(
            api,
            "vc",
            [
                rec("a", {"class": "server", "name": "srv", "identifiers": {"serial_number": "SN-1"}}),
                rec("b", {"class": "server", "name": "srv-b", "identifiers": {"serial_number": "sn-1"}}),
            ],
        )
        await process(database)
        plan = await items(api, rid2)
        assert set(plan) == {"b"}
        assert plan["b"]["status"] == "ambiguous" and plan["b"]["action"] == "review" and plan["b"]["item"] is None
        assert "another record of this source" in str(plan["b"]["note"])
        # `a` keeps its link.
        assert str(scalar(database, "select ci_id from recon.source_record where external_key = 'a'")) == srv

    run(open_mode(database), scenario)


def test_an_update_planned_by_a_cancelled_run_is_planned_again(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        srv = await new_ci(api, "server", "srv-a", it, serial_number="SN-1")
        renamed = rec("r", {"class": "server", "name": "srv-renamed", "identifiers": {"serial_number": "SN-1"}})
        rid = await send(api, "vc", [renamed])
        await process(database)
        assert (await items(api, rid))["r"]["changes"] == {"name": ["srv-a", "srv-renamed"]}
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", headers=ACTOR))

        # The same record again: its plan was never applied, so it is planned again.
        rid2 = await send(api, "vc", [renamed])
        await process(database)
        plan = await items(api, rid2)
        assert item_id(plan["r"]) == srv and plan["r"]["action"] == "update"
        assert plan["r"]["changes"] == {"name": ["srv-a", "srv-renamed"]}
        assert as_dict((await get_run(api, rid2))["counts"])["update"] == 1

    run(open_mode(database), scenario)


def test_without_mapping_rows_a_source_creates_nothing_and_a_create_decision_holds_until_the_item_exists(
    database: str,
) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        payload: dict[str, object] = {"class": "server", "name": "new-one"}
        rid = await send(api, "vc", [rec("n", payload)])
        await process(database)
        plan = await items(api, rid)
        # No mapping rows: Cairn's field names, but no item is created.
        assert plan["n"]["action"] == "skip" and plan["n"]["status"] == "unmatched"
        assert "does not let this source create items" in str(plan["n"]["note"])
        record = scalar(database, "select id from recon.source_record where external_key = 'n'")
        ok(await api("POST", f"/sync-review/{record}/decide", body={"decision": "create"}, headers=ACTOR))
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", headers=ACTOR))

        rid2 = await send(api, "vc", [rec("n", payload)])
        await process(database)
        plan2 = await items(api, rid2)
        assert plan2["n"]["action"] == "create" and plan2["n"]["matched_by"] == "decision"
        # Step 4 would create the item and link the record to it.
        made = await new_ci(api, "server", "new-one", it)
        with psycopg.connect(database) as conn:
            conn.execute(b"update recon.source_record set ci_id = %s, status = 'matched' where id = %s", (made, record))
        applied(database, rid2)

        # The decision `create` still stands, but the record has its item now: it is linked, not created again.
        rid3 = await send(api, "vc", [rec("n", {**payload, "lifecycle": "active", "name": "new-one-b"})])
        await process(database)
        plan3 = await items(api, rid3)
        assert item_id(plan3["n"]) == made and plan3["n"]["matched_by"] == "sticky"
        assert plan3["n"]["action"] == "update" and plan3["n"]["changes"] == {"name": ["new-one", "new-one-b"]}

        # An `identity` row lets the source create items; it must be the only row of its type.
        await allow_create(api, "vc", "host")
        rows = [
            {"record_type": "host", "target": "identity"},
            {"record_type": "host", "target": "name", "from_field": "n"},
        ]
        refused(await api("PUT", "/sources/vc/mapping", body={"rows": rows}, headers=ACTOR), 422, "only row")
        bad = [{"record_type": "host", "target": "identity", "from_field": "name"}]
        refused(await api("PUT", "/sources/vc/mapping", body={"rows": bad}, headers=ACTOR), 422)
        applied(database, rid3)
        rid4 = await send(api, "vc", [rec("other", {"class": "server", "name": "other-one"})])
        await process(database)
        assert (await items(api, rid4))["other"]["action"] == "create"

    run(open_mode(database), scenario)


def test_clear_or_ignore_after_a_link_drops_the_link(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, it)
        srv = await new_ci(api, "server", "srv", it)
        await send(api, "vc", [rec("x", {"class": "server", "name": "nothing-like-it"})])
        record = scalar(database, "select id from recon.source_record where external_key = 'x'")
        path = f"/sync-review/{record}/decide"
        linked = ok(await api("POST", path, body={"decision": "link", "ci_id": srv}, headers=ACTOR))
        assert item_id(linked) == srv
        cleared = ok(await api("POST", path, body={"decision": "clear"}, headers=ACTOR))
        assert cleared["item"] is None and cleared["decision"] is None
        ok(await api("POST", path, body={"decision": "link", "ci_id": srv}, headers=ACTOR))
        ignored = ok(await api("POST", path, body={"decision": "ignore"}, headers=ACTOR))
        assert ignored["item"] is None and ignored["decision"] == "ignore"
        assert scalar(database, "select ci_id from recon.source_record where id = %s", record) is None

    run(open_mode(database), scenario)


def test_a_link_needs_write_access_to_the_organization_of_the_item(database: str, key: TestKey) -> None:
    e = build(database)
    admin = user(key, "ada", "admin")
    alma = user(key, "alma", "importer")  # writes Alpha Retail; reads IT Shared (shared read)

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/sources", token=admin,
                     body={"code": "alpha-src", "label": "Alpha", "kind": "push", "organization_id": e.retail}),
           201)  # fmt: skip
        await send(api, "alpha-src", [rec("x", {"class": "server", "name": "x"})], token=admin)
        record = scalar(database, "select id from recon.source_record where external_key = 'x'")
        path = f"/sync-review/{record}/decide"
        refused(await api("POST", path, body={"decision": "link", "ci_id": e.it_esx}, token=alma), 403, "item to link")
        assert scalar(database, "select decision from recon.source_record where id = %s", record) is None
        done = ok(await api("POST", path, body={"decision": "link", "ci_id": e.alpha_app}, token=alma))
        assert item_id(done) == e.alpha_app

    run(oidc(database), scenario, FakeIssuer([key]))


def test_a_scoped_caller_adds_only_jobs_of_a_run_and_reads_none(database: str) -> None:
    with psycopg.connect(database) as conn:
        guarded = conn.execute(b"select relrowsecurity from pg_class where oid = 'jobs.job'::regclass").fetchone()
        assert guarded == (True,)
        conn.execute(b"set local role cairn_scoped")
        conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('recon.run', '{\"run_id\": 0}', 't')")
        conn.rollback()
        conn.execute(b"set local role cairn_scoped")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(b"insert into jobs.job (kind, created_by) values ('noop', 't')")
        conn.rollback()
        conn.execute(b"set local role cairn_scoped")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(b"select count(*) from jobs.job")
        conn.rollback()
    # The owner (the worker) still adds and reads every job.
    with psycopg.connect(database) as conn:
        conn.execute(b"insert into jobs.job (kind, created_by) values ('noop', 't')")
    assert scalar(database, "select count(*) from jobs.job where kind = 'noop'") == 1
