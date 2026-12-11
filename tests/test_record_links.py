"""Application delivery sources, step 2: links from a record to an item, by hand (roadmap 8.2, ADR 0050, migration
0054).

- `POST /cis/{ci_id}/record-links` links records of a source to an item with a role; a record may link to several
  items (a repository that builds several components). `DELETE .../record-links/{record_id}` unlinks, and with
  `wrong=true` also writes a refusal; a new link by hand removes the refusal. Every change has a version.
- `GET /cis/{ci_id}/record-links` gives the links with their record; on an application also the links of its
  components and instances.
- `GET /source-records` searches the records of a source and lists the records to link; a record linked to another
  item is marked, not hidden; ignored records leave the list.
- Rights and tenancy: linking needs the right to change the item and to read the record; a link is visible with its
  item; the record only for those who read the records of its source; a search never names a hidden item.

The records are written in SQL, as a run of the source leaves them.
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
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import new_ci, new_org, ok, refused, scalar, user
from test_tenancy_rls import assert_no_leak, build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "record links test"}
PAYLOAD_MARK = "payload-only-for-writers"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("record-links-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"record_links_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def dicts(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list), value
    return [as_dict(x) for x in value]


async def add_source(api: Api, code: str, org: str) -> None:
    body = {"code": code, "label": code.upper(), "kind": "push", "organization_id": org}
    ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)


def new_source(url: str, code: str, org: str) -> None:
    async def scenario(api: Api) -> None:
        await add_source(api, code, org)

    run(Settings(database_url=url), scenario)


def records(url: str, source: str, rtype: str, *keys: str) -> dict[str, int]:
    """A done run of `source` with one record of type `rtype` per key, not linked to any item; their ids by key."""
    found: dict[str, int] = {}
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"insert into recon.run (source_id, state, run_as_roles, started_by) "
            b"select s.id, 'done', '{importer}', 'test' from recon.source s where s.code = %s returning id",
            (source,),
        ).fetchone()
        assert row is not None
        for k in keys:
            payload = json.dumps({"name": k, "url": f"https://git.example/{k}", "default_branch": "main",
                                  "note": PAYLOAD_MARK, "nested": {"x": 1}})  # fmt: skip
            got = conn.execute(
                b"insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash, "
                b"first_seen_run, last_seen_run, last_changed_run, status) "
                b"select s.id, %s, %s, %s::jsonb, sha256(%s::bytea), %s, %s, %s, 'unmatched' "
                b"from recon.source s where s.code = %s returning id",
                (rtype, k, payload, payload.encode(), row[0], row[0], row[0], source),
            ).fetchone()
            assert got is not None
            found[k] = int(got[0])
    return found


async def link(api: Api, ci: str, ids: list[int], role: str = "source_code", token: str | None = None) -> Answer:
    body = {"record_ids": ids, "role": role}
    return await api("POST", f"/cis/{ci}/record-links", body=body, headers=None if token else ACTOR, token=token)


def keys_of(found: dict[str, object]) -> list[str]:
    return [str(x["key"]) for x in dicts(found["links"])]


# --- AC1: link, search, unlink, refuse ------------------------------------------------------------------------------


def test_ac1_link_records_by_hand_search_them_and_unlink(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        await add_source(api, "git-corp", org)
        ids = records(database, "git-corp", "repository", "pay/api", "pay/ui", "pay/sandbox")
        api_comp = await new_ci(api, "component", "payments-api", org)
        batch = await new_ci(api, "component", "payments-batch", org)

        # A role from the list; one record may link to two components (a repository that builds both).
        found = ok(await link(api, api_comp, [ids["pay/api"]]))
        assert found["may_change"] is True and found["class"] == "component"
        assert {"source_code", "quality", "package", "scan", "runtime"} <= {
            str(r["code"]) for r in dicts(found["roles"])
        }
        first = dicts(found["links"])[0]
        assert (first["source"], first["record_type"], first["key"]) == ("git-corp", "repository", "pay/api")
        assert (first["role"], first["role_label"], first["method"], first["own"]) == (
            "source_code", "Source code", "manual", True)  # fmt: skip
        assert first["linked_by"] == "ada" and as_dict(first["item"])["name"] == "payments-api"
        seen = as_dict(first["record"])
        assert seen["gone"] is False and seen["url"] == "https://git.example/pay/api"
        summary = as_dict(seen["summary"])
        assert summary["default_branch"] == "main" and "nested" not in summary
        ok(await link(api, batch, [ids["pay/api"]], role="package"))
        ok(await link(api, api_comp, [ids["pay/api"], ids["pay/ui"]]))
        assert keys_of(ok(await api("GET", f"/cis/{api_comp}/record-links"))) == ["pay/api", "pay/ui"]

        # Refused: an unknown role, an unknown record, an unknown item.
        refused(await link(api, api_comp, [ids["pay/sandbox"]], role="nothing"), 422, "unknown role")
        refused(await link(api, api_comp, [999_999]), 422, "unknown record")
        refused(await link(api, "00000000-0000-0000-0000-000000000000", [ids["pay/sandbox"]]), 404)

        # The search marks a record linked to another item, and the records to link leave it out.
        page = ok(await api("GET", "/source-records?source=git-corp&q=PAY/API"))
        hits = dicts(page["items"])
        assert [h["key"] for h in hits] == ["pay/api"]
        assert {as_dict(x["item"])["name"] for x in dicts(hits[0]["links"])} == {"payments-api", "payments-batch"}
        to_link = ok(await api("GET", "/source-records?source=git-corp&filter=to_link"))
        assert [h["key"] for h in dicts(to_link["items"])] == ["pay/sandbox"]
        refused(await api("GET", "/source-records?source=no-such-source"), 404)

        # Ignore a record (the review decision): it leaves the records to link.
        ok(await api("POST", f"/sync-review/{ids['pay/sandbox']}/decide", body={"decision": "ignore"}, headers=ACTOR))
        to_link = ok(await api("GET", "/source-records?source=git-corp&filter=to_link"))
        assert to_link["items"] == []
        ignored = dicts(ok(await api("GET", "/source-records?source=git-corp&filter=ignored"))["items"])
        assert [(h["key"], h["decision"]) for h in ignored] == [("pay/sandbox", "ignore")]

        # Unlink as wrong: a refusal; linking again by hand removes it. Every change has a version.
        found = ok(await api("DELETE", f"/cis/{api_comp}/record-links/{ids['pay/ui']}?wrong=true", headers=ACTOR))
        assert keys_of(found) == ["pay/api"]
        assert [(r["key"], r["refused_by"]) for r in dicts(found["refusals"])] == [("pay/ui", "ada")]
        refused(await api("DELETE", f"/cis/{api_comp}/record-links/{ids['pay/ui']}", headers=ACTOR), 404)
        found = ok(await link(api, api_comp, [ids["pay/ui"]], role="quality"))
        assert found["refusals"] == [] and keys_of(found) == ["pay/api", "pay/ui"]
        found = ok(await api("DELETE", f"/cis/{api_comp}/record-links/{ids['pay/ui']}?wrong=true", headers=ACTOR))
        found = ok(await api("DELETE", f"/cis/{api_comp}/record-refusals/{ids['pay/ui']}", headers=ACTOR))
        assert found["refusals"] == []
        history = [(h["kind"], h["op"], h["key"]) for h in dicts(found["history"])]
        assert history[0] == ("refusal", "D", "pay/ui")
        assert {("link", "I", "pay/api"), ("link", "D", "pay/ui"), ("refusal", "I", "pay/ui")} <= set(history)
        assert dicts(found["history"])[0]["reason"] == "record links test"

        # A record that the source no longer sends is marked gone; the link stays.
        with psycopg.connect(database) as conn:
            conn.execute(b"update recon.source_record set missing_runs = 5 where id = %s", (ids["pay/api"],))
        found = ok(await api("GET", f"/cis/{api_comp}/record-links"))
        assert as_dict(dicts(found["links"])[0]["record"])["gone"] is True

        # A deleted item keeps its links as they were.
        assert (await api("DELETE", f"/cis/{batch}", headers=ACTOR)).status == 204
        refused(await link(api, batch, [ids["pay/ui"]]), 422, "deleted")

    run(open_mode(database), scenario)


# --- AC2: the application sees its components and instances ---------------------------------------------------------


def test_ac2_an_application_shows_the_links_of_its_components_and_instances(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        await add_source(api, "git-corp", org)
        await add_source(api, "ocp", org)
        repo = records(database, "git-corp", "repository", "pay/api")
        wl = records(database, "ocp", "workload", "dc1/pay-prod/Deployment/api")
        app = await new_ci(api, "application", "payments", org)
        comp = await new_ci(api, "component", "payments-api", org)
        inst = await new_ci(api, "openshift_workload", "payments-api-prod", org)
        for rel, source, target in (("contains", app, comp), ("instance_of", inst, comp)):
            body = {"rel_type": rel, "source_id": source, "target_id": target, "attrs": {}}
            ok(await api("POST", "/relationships", body=body, headers=ACTOR), 201)
        ok(await link(api, comp, [repo["pay/api"]]))
        ok(await link(api, inst, [wl["dc1/pay-prod/Deployment/api"]], role="runtime"))

        found = ok(await api("GET", f"/cis/{app}/record-links"))
        got = {(str(x["key"]), as_dict(x["item"])["name"], x["own"]) for x in dicts(found["links"])}
        assert got == {("pay/api", "payments-api", False), ("dc1/pay-prod/Deployment/api", "payments-api-prod", False)}
        # A component shows its own links only.
        assert keys_of(ok(await api("GET", f"/cis/{comp}/record-links"))) == ["pay/api"]

    run(open_mode(database), scenario)


# --- AC3: rights and tenancy -----------------------------------------------------------------------------------------


def test_ac3_rights_and_tenancy_of_links(database: str, key: TestKey) -> None:
    e = build(database)
    new_source(database, "it-git", e.it)
    new_source(database, "retail-git", e.retail)
    it_ids = records(database, "it-git", "repository", "it/core")
    retail_ids = records(database, "retail-git", "repository", "retail/shop", "retail/shared")
    root = user(key, "root", "admin")
    alma = user(key, "alma", "product-owner")  # writes Alpha Retail
    zelda = user(key, "zelda", "product-owner")  # writes Zeta Health
    rita = user(key, "rita", "rssi")  # only reads

    async def scenario(api: Api) -> None:
        # A component of the IT department (shared_read), linked to its repository by an administrator.
        body = {"class": "component", "name": "checkout-core", "organization_id": e.it, "lifecycle": "active"}
        core = str(ok(await api("POST", "/cis", body=body, token=root), 201)["id"])
        ok(await link(api, core, [it_ids["it/core"]], token=root))

        # A unit reads the link with the shared component, but not the record of the IT source, and cannot change it.
        found = ok(await api("GET", f"/cis/{core}/record-links", token=alma))
        assert found["may_change"] is False
        only = dicts(found["links"])[0]
        assert only["key"] == "it/core" and only["record"] is None
        assert PAYLOAD_MARK not in json.dumps(found)
        refused(await api("DELETE", f"/cis/{core}/record-links/{it_ids['it/core']}", token=alma), 403)
        refused(await link(api, core, [retail_ids["retail/shop"]], token=alma), 403)
        # A record of a source the unit may not read is unknown to it.
        refused(await link(api, e.alpha_inst, [it_ids["it/core"]], token=alma), 422, "unknown record")
        # A role that only reads may change nothing.
        refused(await link(api, e.alpha_inst, [retail_ids["retail/shop"]], token=rita), 403)

        # The unit links a record of its own source to its own instance, and reads the record.
        found = ok(await link(api, e.alpha_inst, [retail_ids["retail/shop"]], role="runtime", token=alma))
        mine = dicts(found["links"])[0]
        assert mine["linked_by"] == "alma" and as_dict(mine["record"])["url"] == "https://git.example/retail/shop"
        assert dicts(found["history"])[0]["actor"] == "alma"

        # Another unit sees nothing of it.
        refused(await api("GET", f"/cis/{e.alpha_inst}/record-links", token=zelda), 404)
        refused(await link(api, e.alpha_inst, [retail_ids["retail/shared"]], token=zelda), 404)
        assert dicts(ok(await api("GET", "/source-records", token=zelda))["items"]) == []

        # A record of the unit's source linked to an item of another unit: the search never names that item.
        ok(await link(api, e.zeta_inst, [retail_ids["retail/shared"]], token=root))
        page = ok(await api("GET", "/source-records?source=retail-git", token=alma))
        shared = {str(x["key"]): x for x in dicts(page["items"])}["retail/shared"]
        assert shared["links"] == []
        for path in ("/source-records?source=retail-git", "/source-records?q=retail", "/source-records?filter=to_link",
                     f"/cis/{e.alpha_inst}/record-links", f"/cis/{core}/record-links"):  # fmt: skip
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        # The unit's view of the IT source holds nothing.
        assert dicts(ok(await api("GET", "/source-records?source=it-git", token=alma))["items"]) == []

    run(oidc(database), scenario, FakeIssuer([key]))
    # The history keeps the owner of the item when each version was written.
    assert scalar(database, "select count(*) from recon.record_link_history where org_id is null") == 0


# --- AC4: the database guards ----------------------------------------------------------------------------------------


def test_ac4_direct_writes_need_a_change_set_and_keep_the_copy_of_the_record(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        await add_source(api, "git-corp", org)
        ids = records(database, "git-corp", "repository", "pay/api")
        comp = await new_ci(api, "component", "payments-api", org)
        with psycopg.connect(database) as conn, pytest.raises(psycopg.Error, match="change set"):
            conn.execute(b"insert into recon.record_link (record_id, ci_id, role, linked_by) values (%s, %s, "
                         b"'source_code', 'x')", (ids["pay/api"], comp))  # fmt: skip
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('sql', 'test', gen_random_uuid(), null)")
            conn.execute(b"insert into recon.record_link (record_id, ci_id, role, linked_by, external_key) values "
                         b"(%s, %s, 'source_code', 'someone', 'forged')", (ids["pay/api"], comp))  # fmt: skip
            row = conn.execute(b"select external_key, linked_by from recon.record_link").fetchone()
            assert row == ("pay/api", "sql")
            with pytest.raises(psycopg.Error, match="cannot change"):
                conn.execute(b"update recon.record_link set ci_id = gen_random_uuid()")

    run(open_mode(database), scenario)


# --- AC5: the search on a source of many records ---------------------------------------------------------------------


def test_ac5_the_search_stays_fast_on_a_source_of_many_records(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        await add_source(api, "git-big", org)
        with psycopg.connect(database) as conn:
            row = conn.execute(
                b"insert into recon.run (source_id, state, run_as_roles, started_by) "
                b"select s.id, 'done', '{importer}', 'test' from recon.source s where s.code = 'git-big' returning id"
            ).fetchone()
            assert row is not None
            conn.execute(
                b"insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash, "
                b"first_seen_run, last_seen_run, last_changed_run, status) "
                b"select s.id, 'repository', 'team-' || (g %% 100) || '/repo-' || g, "
                b"jsonb_build_object('name', 'repo-' || g, 'url', 'https://git.example/repo-' || g), "
                b"sha256(g::text::bytea), %s, %s, %s, 'unmatched' "
                b"from recon.source s, generate_series(1, 5000) g where s.code = 'git-big'",
                (row[0], row[0], row[0]),
            )
            conn.execute(b"analyze recon.source_record")
        start = time.monotonic()
        page = ok(await api("GET", "/source-records?source=git-big&q=repo-4999"))
        found = ok(await api("GET", "/source-records?source=git-big&filter=to_link&limit=200"))
        elapsed = time.monotonic() - start
        assert [h["key"] for h in dicts(page["items"])] == ["team-99/repo-4999"]
        assert found["more"] is True and len(dicts(found["items"])) == 200
        assert elapsed < 5, elapsed

    run(open_mode(database), scenario)


# --- Review fixes ----------------------------------------------------------------------------------------------------


def test_review_a_unit_changes_and_marks_wrong_a_link_to_a_record_it_cannot_read(database: str, key: TestKey) -> None:
    """An administrator links a record of the IT source to an item of a unit. The unit may change that item, but not
    read the records of the IT source: it still changes the role of the link and marks it wrong (it sees the link),
    yet it cannot link that record to another item."""
    e = build(database)
    new_source(database, "it-git", e.it)
    it_ids = records(database, "it-git", "repository", "it/core")
    root = user(key, "root", "admin")
    alma = user(key, "alma", "product-owner")  # writes Alpha Retail

    async def scenario(api: Api) -> None:
        ok(await link(api, e.alpha_inst, [it_ids["it/core"]], token=root))
        found = ok(await api("GET", f"/cis/{e.alpha_inst}/record-links", token=alma))
        assert found["may_change"] is True and dicts(found["links"])[0]["record"] is None

        # A new role for the link it sees: no "unknown record".
        found = ok(await link(api, e.alpha_inst, [it_ids["it/core"]], role="quality", token=alma))
        assert [(x["key"], x["role"]) for x in dicts(found["links"])] == [("it/core", "quality")]
        # The record itself stays unknown to it for another item.
        refused(await link(api, e.alpha_app, [it_ids["it/core"]], token=alma), 422, "unknown record")

        # Marked wrong: unlinked, and refused with the identity of the record.
        path = f"/cis/{e.alpha_inst}/record-links/{it_ids['it/core']}?wrong=true"
        found = ok(await api("DELETE", path, headers={"X-Change-Reason": "not ours"}, token=alma))
        assert found["links"] == []
        assert [(r["source"], r["record_type"], r["key"], r["refused_by"]) for r in dicts(found["refusals"])] == [
            ("it-git", "repository", "it/core", "alma")
        ]
        history = [(h["kind"], h["op"], h["key"]) for h in dicts(found["history"])]
        assert {("link", "U", "it/core"), ("link", "D", "it/core"), ("refusal", "I", "it/core")} <= set(history)
        found = ok(await api("DELETE", f"/cis/{e.alpha_inst}/record-refusals/{it_ids['it/core']}", token=alma))
        assert found["refusals"] == []
        # Without a link to take it from, a refusal still needs a record the caller reads.
        refused(await api("DELETE", path, token=alma), 404)

    run(oidc(database), scenario, FakeIssuer([key]))


def test_review_direct_sql_as_the_scoped_role_cannot_bypass_the_rules(database: str, key: TestKey) -> None:
    """The rules hold for any statement that runs as cairn_scoped, not only for the functions the API calls: no link,
    unlink or refusal without the right to change the item, no history row by hand, no history of another unit."""
    e = build(database)
    new_source(database, "it-git", e.it)
    new_source(database, "retail-git", e.retail)
    it_ids = records(database, "it-git", "repository", "it/core")
    retail_ids = records(database, "retail-git", "repository", "retail/shop")
    root = user(key, "root", "admin")

    async def scenario(api: Api) -> None:
        body = {"class": "component", "name": "checkout-core", "organization_id": e.it, "lifecycle": "active"}
        core = str(ok(await api("POST", "/cis", body=body, token=root), 201)["id"])
        ok(await link(api, core, [it_ids["it/core"]], token=root))
        ok(await link(api, e.zeta_inst, [retail_ids["retail/shop"]], token=root))
        ok(await api("DELETE", f"/cis/{e.zeta_inst}/record-links/{retail_ids['retail/shop']}?wrong=true", token=root))
        ok(await link(api, e.zeta_inst, [retail_ids["retail/shop"]], token=root))

        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('alma', 'direct sql', gen_random_uuid(), null)")
            conn.execute(b"select rights.set_caller(array['product-owner'], 'sub-alma')")
            assert scalar_of(conn, b"select current_user") == "cairn_scoped"

            def fails(sql: bytes, params: tuple[object, ...], match: str) -> None:
                with pytest.raises(psycopg.Error, match=match), conn.transaction():
                    conn.execute(sql, params)

            # The shared IT component: read, not written.
            assert scalar_of(conn, b"select count(*) from recon.record_link where ci_id = %s", (core,)) == 1
            fails(b"delete from recon.record_link where ci_id = %s", (core,), "write access")
            fails(b"update recon.record_link set role = 'quality' where ci_id = %s", (core,), "write access")
            fails(b"insert into recon.link_refusal (record_id, ci_id, refused_by) values (%s, %s, 'x')",
                  (it_ids["it/core"], core), "write access")  # fmt: skip
            # An item of another unit is unknown; so are its links, refusals and history.
            insert = (
                b"insert into recon.record_link (record_id, ci_id, role, linked_by) values (%s, %s, 'quality', 'x')"
            )
            fails(insert, (retail_ids["retail/shop"], e.zeta_inst), "unknown configuration item")
            for table in (b"record_link", b"link_refusal", b"record_link_history"):
                count = b"select count(*) from recon." + table + b" where ci_id = %s"
                assert scalar_of(conn, count, (e.zeta_inst,)) == 0
            assert scalar_of(conn, b"select count(*) from recon.record_link_history") == 1  # the IT link: shared
            # A history row only from the triggers.
            forged = (
                b"insert into recon.record_link_history (kind, op, record_id, ci_id, change_set_id, org_id, snapshot) "
                b"values ('link', 'D', %s, %s, nullif(current_setting('cmdb.change_set_id', true), '')::bigint, %s, "
                b"'{}')"
            )
            fails(forged, (it_ids["it/core"], core, e.it), "row-level security")

    run(oidc(database), scenario, FakeIssuer([key]))


def scalar_of(conn: psycopg.Connection[tuple[object, ...]], sql: bytes, params: tuple[object, ...] = ()) -> object:
    row = conn.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


def test_review_a_record_is_gone_when_marked_gone_or_not_seen_for_too_long(database: str) -> None:
    """The three ways a linked record is "gone" (ADR 0050, point 6): marked gone by the missing step, missing in as
    many full runs as the grace of its source (AC1), or not seen for longer than `stale_after_hours`. A record seen
    within those limits is not gone; the links stay."""

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        await add_source(api, "git-corp", org)
        ids = records(database, "git-corp", "repository", "pay/fresh", "pay/marked", "pay/stale", "pay/grace")
        comp = await new_ci(api, "component", "payments-api", org)
        ok(await link(api, comp, list(ids.values())))

        def gone(found: dict[str, object]) -> dict[str, object]:
            return {str(x["key"]): as_dict(x["record"])["gone"] for x in dicts(found["links"])}

        with psycopg.connect(database) as conn:
            conn.execute(b"update recon.source_record set status = 'gone' where id = %s", (ids["pay/marked"],))
            conn.execute(b"update recon.source_record set last_seen_at = now() - interval '3 hours' where id = %s",
                         (ids["pay/stale"],))  # fmt: skip
            # One full run missing, under the grace of 2 runs.
            conn.execute(b"update recon.source_record set missing_runs = 1 where id = %s", (ids["pay/grace"],))
        found = ok(await api("GET", f"/cis/{comp}/record-links"))
        # No stale_after_hours yet: a record not seen for 3 hours is not gone.
        assert gone(found) == {"pay/fresh": False, "pay/marked": True, "pay/stale": False, "pay/grace": False}

        with psycopg.connect(database) as conn:
            conn.execute(b"update recon.source set stale_after_hours = 2 where code = 'git-corp'")
        found = ok(await api("GET", f"/cis/{comp}/record-links"))
        assert gone(found) == {"pay/fresh": False, "pay/marked": True, "pay/stale": True, "pay/grace": False}
        assert len(dicts(found["links"])) == 4

    run(open_mode(database), scenario)
