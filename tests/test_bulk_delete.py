"""Phase 6, step 13: delete preview and bulk delete (roadmap 6.7, part 1, ADR 0060, migration 0068).

- The preview writes nothing, and says what deleting the items does: the relationships deleted with them, what depends
  on them, and what else goes away (the counts that `cmdb`, `party`, `recon` and `vuln` publish).
- Apply deletes every item in one change set with the reason, or none; the call is in the log of API calls, and an
  item can be restored after.
- An item the caller may not delete cancels the whole call (403 from the triggers), and the preview names it.
- A set that changed between the preview and the apply gives 409 and deletes nothing (an item more, an item less, or
  another item with the same count).
- A scoped caller learns nothing of the items of other organizations from a preview.
- The functions are SECURITY INVOKER and the preview is STABLE; the counts of the modules come from the functions
  `<schema>.ci_delete_effects(uuid[])` they publish, and only those of the owner of the tables are called.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg.types.json import Jsonb

from cairn import demo
from cairn.config import Settings
from test_api_log import Client, logged, run_app
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, assert_no_leak, build, scalar, token

REASON = {"X-Actor": "olga", "X-Change-Reason": "retire the alpha applications"}
ALPHA_APPS = {
    "v": 1,
    "class": "application",
    "where": {"field": "name", "op": "starts_with", "value": "alpha-app"},
}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("bulk-delete-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "bulk_delete")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def live(url: str, *ids: str) -> set[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select id::text from cmdb.ci where id = any (%s::uuid[]) and deleted_at is null", (list(ids),)
        ).fetchall()
    return {str(r[0]) for r in rows}


def writes(url: str) -> tuple[object, ...]:
    """Counters of every kind of write a delete makes: change sets, item and relationship versions, deleted items."""
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"select (select count(*) from cmdb.change_set), (select count(*) from cmdb.ci_history), "
            b"(select count(*) from cmdb.ci_rel_history), (select count(*) from cmdb.ci where deleted_at is not null)"
        ).fetchone()
    assert row is not None
    return tuple(row)


def effects(preview: dict[str, object]) -> dict[str, int]:
    found = preview["effects"]
    assert isinstance(found, list)
    return {str(as_dict(e)["code"]): int(str(as_dict(e)["count"])) for e in found}


def _contact_and_identifier(url: str, e: Estate) -> None:
    """Alma is the owner of alpha-app; alpha-app has a serial number."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup', 'test data')")
        conn.execute(
            b"insert into party.ci_contact (ci_id, party_id, role) values (%s, %s, "
            b"(select code from party.contact_role order by code limit 1))",
            (e.alpha_app, e.alma),
        )
        conn.execute(
            b"insert into cmdb.ci_identifier (ci_id, kind, value, normalized) "
            b"values (%s, 'serial_number', 'BULK-1', 'BULK-1')",
            (e.alpha_app,),
        )


# --- AC: the preview writes nothing and says what goes away ----------------------------------------------------------


def test_the_preview_writes_nothing_and_says_what_goes_away_with_the_items(database: str) -> None:
    e = build(database)
    _contact_and_identifier(database, e)
    before = writes(database)

    async def scenario(api: Api) -> tuple[dict[str, object], dict[str, object]]:
        one = ok(await api("GET", f"/cis/{e.alpha_inst}/delete-preview"))
        many = ok(await api("POST", "/bulk/cis/delete", body={"ids": [e.alpha_app, e.alpha_inst, e.alpha_app]}))
        return one, many

    one, many = run(Settings(database_url=database), scenario)
    assert writes(database) == before, "a preview writes nothing"

    # One item: alpha-inst runs on it-esx and is contained by alpha-app.
    assert one["count"] == 1 and one["refused_count"] == 0 and one["missing_count"] == 0
    rels = as_dict(one["relationships"])
    assert rels["total"] == 2 and rels["within"] == 0
    groups = {(as_dict(g)["rel_type"], as_dict(g)["direction"]): as_dict(g) for g in rels["groups"]}  # type: ignore[attr-defined]
    runs_on = groups[("runs_on", "outgoing")]
    assert runs_on["count"] == 1 and runs_on["label"] == "runs on"
    assert [as_dict(x)["name"] for x in runs_on["items"]] == ["it-esx"]  # type: ignore[attr-defined]
    assert ("contains", "incoming") in groups
    # alpha-app contains alpha-inst: the failure of the instance impacts the application.
    assert as_dict(one["impact"])["items"] >= 1  # type: ignore[operator]
    assert {"identifiers", "contacts", "software_lists", "open_vulnerabilities", "record_links"} <= set(effects(one))

    # The set: each id once; the relationship between its two items counts once, as `within`.
    assert many["count"] == 2 and many["missing_count"] == 0
    assert {as_dict(x)["name"] for x in many["items"]} == {"alpha-app", "alpha-inst"}  # type: ignore[attr-defined]
    assert as_dict(many["relationships"])["within"] == 1
    assert effects(many)["contacts"] == 1 and effects(many)["identifiers"] == 1
    assert {as_dict(c)["class"]: as_dict(c)["count"] for c in many["classes"]} == {  # type: ignore[attr-defined]
        "application": 1,
        "application_instance": 1,
    }
    assert many["read_isolated"] is False
    assert len(str(many["token"])) == 32


def test_a_preview_of_ids_that_are_unknown_or_deleted_lists_them_as_missing(database: str) -> None:
    e = build(database)
    unknown = "00000000-0000-4000-8000-000000000001"

    async def scenario(api: Api) -> dict[str, object]:
        assert (await api("DELETE", f"/cis/{e.alpha_app2}", headers=REASON)).status == 204
        assert (await api("GET", f"/cis/{e.alpha_app2}/delete-preview")).status == 404
        assert (await api("GET", f"/cis/{unknown}/delete-preview")).status == 404
        return ok(await api("POST", "/bulk/cis/delete", body={"ids": [e.alpha_app, e.alpha_app2, unknown]}))

    preview = run(Settings(database_url=database), scenario)
    assert preview["count"] == 1 and preview["missing_count"] == 2
    assert set(map(str, preview["missing"])) == {e.alpha_app2, unknown}  # type: ignore[call-overload]


# --- AC: apply writes all or nothing, in one change set with the reason ----------------------------------------------


def test_apply_deletes_every_item_in_one_change_set_with_the_reason_and_keeps_it_in_the_api_log(database: str) -> None:
    e = build(database)
    ids = [e.alpha_app, e.alpha_inst]

    async def scenario(api: Client) -> dict[str, object]:
        preview = ok(await api("POST", "/bulk/cis/delete", body={"ids": ids}))
        body = {"ids": ids, "expected_count": preview["count"], "expected_token": preview["token"]}
        # A reason is required, and the count of the preview.
        no_reason = await api("POST", "/bulk/cis/delete?apply=true", body=body, headers={"X-Actor": "olga"})
        assert no_reason.status == 422, no_reason.body
        no_count = await api("POST", "/bulk/cis/delete?apply=true", body={"ids": ids}, headers=REASON)
        assert no_count.status == 422, no_count.body
        assert live(database, *ids) == set(ids)
        done = ok(await api("POST", "/bulk/cis/delete?apply=true", body=body, headers=REASON))
        await api.flush()
        return done

    done = run_app(Settings(database_url=database), scenario)
    assert done["deleted"] == 2
    change = done["change_set_id"]
    assert live(database, *ids) == set()
    with psycopg.connect(database) as conn:
        assert conn.execute(b"select reason, actor from cmdb.change_set where id = %s", (change,)).fetchone() == (
            "retire the alpha applications",
            "olga",
        )
        versions = conn.execute(
            b"select count(*), count(distinct change_set_id) from cmdb.ci_history "
            b"where ci_id = any (%s::uuid[]) and op = 'D'",
            (ids,),
        ).fetchone()
        assert versions == (2, 1)
        # The relationships of both items went with them, in the same change set.
        assert conn.execute(
            b"select count(*) from cmdb.ci_rel where id = any (%s::uuid[]) and deleted_at is null", (e.alpha_rels,)
        ).fetchone() == (0,)
    calls = logged(database, "route = '/bulk/cis/delete' and status = 200 and change_set_id is not null")
    assert [c["change_set_id"] for c in calls] == [change]

    # Each item can be restored after.
    async def restore(api: Api) -> None:
        ok(await api("POST", f"/cis/{e.alpha_app}/restore", headers=REASON))

    run(Settings(database_url=database), restore)
    assert live(database, e.alpha_app) == {e.alpha_app}


def test_apply_by_query_deletes_every_result_and_refuses_a_query_at_a_past_date(database: str) -> None:
    e = build(database)

    async def scenario(api: Api) -> dict[str, object]:
        preview = ok(await api("POST", "/bulk/cis/delete", body={"query": ALPHA_APPS}))
        assert preview["count"] == 2
        past = await api("POST", "/bulk/cis/delete", body={"query": {**ALPHA_APPS, "at": "2020-01-01T00:00:00Z"}})
        assert past.status == 422 and "date" in str(past.body), past.body
        both = await api("POST", "/bulk/cis/delete", body={"query": ALPHA_APPS, "ids": [e.alpha_app]})
        assert both.status == 422, both.body
        body = {"query": ALPHA_APPS, "expected_count": 2, "expected_token": preview["token"]}
        return ok(await api("POST", "/bulk/cis/delete?apply=true", body=body, headers=REASON))

    assert run(Settings(database_url=database), scenario)["deleted"] == 2
    assert live(database, e.alpha_app, e.alpha_app2, e.alpha_inst) == {e.alpha_inst}
    # A query that finds more than the limit is refused before anything is written.
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error, match="finds more than 1 items"):
        conn.execute(b"select cmdb.search_ids(%s, 1)", (Jsonb({"v": 1, "class": "application"}),))


# --- AC: a row the caller may not change cancels the whole call ------------------------------------------------------


def test_an_item_the_caller_may_not_delete_cancels_the_whole_call_and_the_preview_names_it(
    database: str, key: TestKey
) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")  # may delete applications of Alpha Retail; reads the IT servers
    ids = [e.alpha_app, e.it_esx]
    before = writes(database)

    async def scenario(api: Api) -> None:
        preview = ok(await api("POST", "/bulk/cis/delete", token=alma, body={"ids": ids}))
        assert preview["count"] == 2 and preview["refused_count"] == 1
        refused = [as_dict(r) for r in preview["refused"]]  # type: ignore[attr-defined]
        assert [(r["name"], r["class"]) for r in refused] == [("it-esx", "server")]
        assert "deleting items of class" in str(refused[0]["reason"])
        body = {"ids": ids, "expected_count": 2, "expected_token": preview["token"]}
        refused_call = await api("POST", "/bulk/cis/delete?apply=true", token=alma, body=body, headers=REASON)
        assert refused_call.status == 403, refused_call.body
        # Without the server, the call goes through.
        mine = ok(await api("POST", "/bulk/cis/delete", token=alma, body={"ids": [e.alpha_app]}))
        assert mine["refused_count"] == 0
        body = {"ids": [e.alpha_app], "expected_count": 1}
        ok(await api("POST", "/bulk/cis/delete?apply=true", token=alma, body=body, headers=REASON))

    assert live(database, *ids) == set(ids)
    assert writes(database) == before
    run(oidc(database), scenario, FakeIssuer([key]))
    assert live(database, *ids) == {e.it_esx}

    # By SQL as cairn_scoped, the trigger refuses the server, and nothing of the set is deleted.
    with psycopg.connect(database) as conn:
        conn.execute(
            b"select cmdb.begin_change('alma', 'by sql', null, null, 'api', 'sub-alma', array['product-owner'])"
        )
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(b"select cmdb.bulk_delete(%s::uuid[], null, 2, null)", ([e.alpha_app2, e.it_esx],))
        assert refused.value.sqlstate == "CMD03"
    assert live(database, e.alpha_app2, e.it_esx) == {e.alpha_app2, e.it_esx}


# --- AC: a set changed between the preview and the apply gives 409 ---------------------------------------------------


def test_a_set_that_changed_since_the_preview_gives_409_and_deletes_nothing(database: str) -> None:
    e = build(database)

    async def scenario(api: Api) -> None:
        by_ids = ok(await api("POST", "/bulk/cis/delete", body={"ids": [e.alpha_app, e.alpha_app2]}))
        by_query = ok(await api("POST", "/bulk/cis/delete", body={"query": ALPHA_APPS}))
        assert by_ids["count"] == by_query["count"] == 2
        # Someone deletes alpha-app2 and adds alpha-app3: the same count, another set.
        assert (await api("DELETE", f"/cis/{e.alpha_app2}", headers=REASON)).status == 204
        body = {"class": "application", "name": "alpha-app3", "organization_id": e.retail}
        ok(await api("POST", "/cis", body=body, headers=REASON), 201)
        for body in (
            {"ids": [e.alpha_app, e.alpha_app2], "expected_count": 2},
            {"query": ALPHA_APPS, "expected_count": 2, "expected_token": by_query["token"]},
            {"query": ALPHA_APPS, "expected_count": 1},
        ):
            changed = await api("POST", "/bulk/cis/delete?apply=true", body=body, headers=REASON)
            assert changed.status == 409, (body, changed.body)

    run(Settings(database_url=database), scenario)
    assert live(database, e.alpha_app) == {e.alpha_app}
    assert scalar(database, "select count(*) from cmdb.ci where name = 'alpha-app3' and deleted_at is null") == 1


# --- AC: nothing of other organizations ------------------------------------------------------------------------------


def test_a_scoped_preview_shows_nothing_of_the_items_of_other_organizations(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        # it-esx hosts zeta-inst, contained by zeta-app: both are of unit B.
        shared = await api("GET", f"/cis/{e.it_esx}/delete-preview", token=alma)
        assert_no_leak(e, "delete preview of a shared server", shared)
        body = ok(shared)
        assert body["read_isolated"] is True
        assert as_dict(body["relationships"])["total"] == 1  # alpha-inst only
        assert as_dict(body["impact"])["hidden"] >= 2  # zeta-inst and zeta-app, counted, never named
        for ids in ([e.alpha_app2], [e.alpha_app], [e.alpha_moved]):
            reply = await api("POST", "/bulk/cis/delete", token=alma, body={"ids": ids})
            assert_no_leak(e, f"bulk delete preview of {ids}", reply)
        # An id of unit B is only "missing", as an id that does not exist: the answer gives back the id asked, nothing
        # more.
        hidden = ok(await api("POST", "/bulk/cis/delete", token=alma, body={"ids": [e.zeta_app, e.alpha_app]}))
        assert hidden["count"] == 1 and hidden["missing_count"] == 1 and hidden["missing"] == [e.zeta_app]
        assert_no_leak(e, "bulk delete preview with a hidden id", Answer(200, {}, {**hidden, "missing": []}))
        assert (await api("GET", f"/cis/{e.zeta_app}/delete-preview", token=alma)).status == 404
        by_query = await api("POST", "/bulk/cis/delete", token=alma, body={"query": {"v": 1, "class": "application"}})
        assert_no_leak(e, "bulk delete preview by query", by_query)
        # A hidden item is not deleted: the set has only the items alma reads.
        body2 = {"ids": [e.zeta_app], "expected_count": 0}
        done = ok(await api("POST", "/bulk/cis/delete?apply=true", token=alma, body=body2, headers=REASON))
        assert done["deleted"] == 0

    run(oidc(database), scenario, FakeIssuer([key]))
    assert live(database, e.zeta_app) == {e.zeta_app}


# --- The functions ---------------------------------------------------------------------------------------------------


def test_the_functions_run_as_the_caller_and_the_preview_is_stable(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select p.oid::regprocedure::text, p.prosecdef, p.provolatile from pg_proc p "
            b"join pg_namespace n on n.oid = p.pronamespace "
            b"where p.proname in ('delete_preview', 'bulk_delete', 'search_ids', 'ci_delete_effects', "
            b"'delete_targets', 'delete_relationships_json', 'delete_impact_json', 'delete_effects_json', "
            b"'delete_items_json')"
        ).fetchall()
        found = {str(r[0]): (r[1], r[2]) for r in rows}
        # A function of that name owned by another role is never called.
        conn.execute(b"create role bulk_stranger")
        conn.execute(b"create schema stranger authorization bulk_stranger")
        conn.execute(b"set role bulk_stranger")
        conn.execute(
            b"create function stranger.ci_delete_effects(p uuid[]) returns jsonb language sql "
            b'as $$ select \'[{"code": "stranger", "label": "x", "count": 1}]\'::jsonb $$'
        )
        conn.execute(b"reset role")
        # Nor a VOLATILE one, even of the owner: the preview is STABLE and must not call a function that may write.
        assert conn.execute(
            b"select c.relowner = (select r.oid from pg_roles r where r.rolname = current_user) "
            b"from pg_class c where c.oid = 'cmdb.ci'::regclass"
        ).fetchone() == (True,)
        conn.execute(b"create schema bulk_volatile")
        conn.execute(
            b"create function bulk_volatile.ci_delete_effects(p uuid[]) returns jsonb language sql volatile "
            b'as $$ select \'[{"code": "volatile", "label": "x", "count": 1}]\'::jsonb $$'
        )
        codes = conn.execute(b"select cmdb.delete_effects_json('{}'::uuid[])").fetchone()
        conn.rollback()  # the role and the schema go: roles belong to the whole cluster
    assert not any(definer for definer, _ in found.values())
    assert found["cmdb.delete_preview(uuid[],jsonb)"][1] == "s"
    assert found["cmdb.bulk_delete(uuid[],jsonb,integer,text)"][1] == "v"
    assert {
        "cmdb.ci_delete_effects(uuid[])",
        "collab.ci_delete_effects(uuid[])",
        "party.ci_delete_effects(uuid[])",
        "recon.ci_delete_effects(uuid[])",
        "vuln.ci_delete_effects(uuid[])",
    } <= set(found)
    assert codes is not None
    # Changed for phase 7 step 1: the module collab adds its notes and web links (schema `collab`, before `party`).
    # Changed for phase 7 step 2: and its files, after the links.
    # Changed for phase 7 step 3: and its ticket links, after the files.
    assert [e["code"] for e in codes[0]] == [
        "identifiers",
        "notes",
        "links",
        "files",
        "tickets",
        "contacts",
        "record_links",
        "software_lists",
        "open_vulnerabilities",
    ]


# --- The time of a preview and a delete of 2,000 items on the large seed (docs/data-access.md rule 7) ----------------

BULK_SECONDS = 20.0  # about 3 times what a developer machine measures (PostgreSQL 16): 0.5 s and 5.5 s


@pytest.mark.xdist_group("scale")
def test_a_preview_and_a_delete_of_2000_items_on_the_large_seed(postgres: Postgres) -> None:
    """Set CAIRN_BULK_TIMES to a file name to keep the times."""
    url = _new_database(postgres, "bulk_delete_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        found = conn.execute(
            b"select array_agg(id order by name) from (select id, name from cmdb.ci where name like 'demo-big-%%' "
            b"and deleted_at is null order by name limit 2000) x"
        ).fetchone()
        assert found is not None
        ids = found[0]
        assert len(ids) == 2000
        start = time.perf_counter()
        preview = conn.execute(b"select cmdb.delete_preview(%s, null)", (ids,)).fetchone()
        preview_s = time.perf_counter() - start
        assert preview is not None and preview[0]["count"] == 2000
        conn.execute(b"select cmdb.begin_change('tester', 'large bulk delete')")
        start = time.perf_counter()
        done = conn.execute(b"select cmdb.bulk_delete(%s, null, 2000, %s)", (ids, preview[0]["token"])).fetchone()
        delete_s = time.perf_counter() - start
        assert done is not None and done[0]["deleted"] == 2000
    out = os.environ.get("CAIRN_BULK_TIMES")
    if out:
        Path(out).write_text(f"preview {preview_s:.2f} s\ndelete {delete_s:.2f} s\n", encoding="utf-8")
    assert preview_s < BULK_SECONDS and delete_s < BULK_SECONDS, (preview_s, delete_s)
