"""Phase 6, step 14: bulk modify (roadmap 6.7, part 2, ADR 0060, migration 0069).

- The preview writes nothing, and says which items change, from what to what, which would be refused and why, and
  how many items get the lock against the sources.
- Apply changes every item in one change set with the reason, or none; the call is in the log of API calls, each item
  gets one version and the claims of an edit by hand.
- An item the caller may not change cancels the whole call (403 from the triggers), and the preview names it; so do a
  lifecycle change the rules do not allow, a value of the wrong type, and a field managed by a source (422).
- A set that changed between the preview and the apply gives 409 and changes nothing.
- A scoped caller learns nothing of the items of other organizations from a preview.
- The functions are SECURITY INVOKER and the preview is STABLE.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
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
from test_tenancy_rls import _new_database, assert_no_leak, build, scalar, token

REASON = {"X-Actor": "olga", "X-Change-Reason": "move the alpha items to maintenance"}
ALPHA_APPS = {
    "v": 1,
    "class": "application",
    "where": {"field": "name", "op": "starts_with", "value": "alpha-app"},
}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("bulk-update-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "bulk_update")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def items(url: str, *ids: str) -> dict[str, tuple[object, ...]]:
    """id -> (lifecycle, criticality, attrs, row_version) of the items."""
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select id::text, lifecycle, criticality, attrs, row_version from cmdb.ci where id = any (%s::uuid[])",
            (list(ids),),
        ).fetchall()
    return {str(r[0]): tuple(r[1:]) for r in rows}


def writes(url: str) -> tuple[object, ...]:
    """Counters of every kind of write a change makes: change sets, item versions, claims."""
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"select (select count(*) from cmdb.change_set), (select count(*) from cmdb.ci_history), "
            b"(select count(*) from recon.ci_attr_claim)"
        ).fetchone()
    assert row is not None
    return tuple(row)


def by_name(preview: dict[str, object], key: str = "items") -> dict[str, dict[str, object]]:
    found = preview[key]
    assert isinstance(found, list)
    return {str(as_dict(x)["name"]): as_dict(x) for x in found}


def changes_of(item: dict[str, object]) -> dict[str, tuple[object, object]]:
    found = item["changes"]
    assert isinstance(found, list)
    return {str(as_dict(c)["field"]): (as_dict(c)["from"], as_dict(c)["to"]) for c in found}


def owner_sql(url: str, sql: bytes, *params: object) -> None:
    """A write as the owner, in its own change set (test data)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup', 'test data')")
        conn.execute(sql, params)


def server(url: str, name: str, org: str, **attrs: object) -> str:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup', 'test data', null, null, 'sync')")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id, attrs) "
            b"select k.id, %s, 'active', %s, %s from cmdb.ci_class k where k.code = 'server' returning id::text",
            (name, org, Jsonb(attrs)),
        ).fetchone()
    assert row is not None
    return str(row[0])


# --- AC: the preview writes nothing and says what changes ------------------------------------------------------------


def test_the_preview_writes_nothing_and_says_which_items_change_from_what_to_what(database: str) -> None:
    e = build(database)
    owner_sql(database, b"update cmdb.ci set lifecycle = 'maintenance' where id = %s", e.alpha_app2)
    before = writes(database)
    body = {
        "ids": [e.alpha_app, e.alpha_app2, e.alpha_inst, e.alpha_app],
        "changes": {"lifecycle": "maintenance", "criticality": "high"},
    }

    async def scenario(api: Api) -> dict[str, object]:
        return ok(await api("POST", "/bulk/cis/update", body=body))

    preview = run(Settings(database_url=database), scenario)
    assert writes(database) == before, "a preview writes nothing"
    assert preview["count"] == 3 and preview["missing_count"] == 0 and preview["refused_count"] == 0
    assert preview["changed_count"] == 3 and preview["unchanged_count"] == 0
    assert len(str(preview["token"])) == 32
    fields = {as_dict(f)["field"]: as_dict(f)["count"] for f in preview["fields"]}  # type: ignore[attr-defined]
    assert fields == {"lifecycle": 2, "criticality": 3}
    shown = by_name(preview)
    assert changes_of(shown["alpha-app"]) == {"lifecycle": ("Active", "Maintenance"), "criticality": (None, "high")}
    assert changes_of(shown["alpha-app2"]) == {"criticality": (None, "high")}
    # Every item that changes gets the lock against the sources; no source gives these fields.
    assert preview["locks"] == {"items": 3, "sourced": 0}

    # An item that has the values already does not change.
    body2 = {"ids": [e.alpha_app2], "changes": {"lifecycle": "maintenance"}}

    async def again(api: Api) -> dict[str, object]:
        return ok(await api("POST", "/bulk/cis/update", body=body2))

    same = run(Settings(database_url=database), again)
    assert same["changed_count"] == 0 and same["unchanged_count"] == 1 and same["items"] == []


def test_values_no_item_can_take_are_refused_before_anything_else(database: str) -> None:
    e = build(database)

    async def scenario(api: Api) -> None:
        for changes in (
            {},
            {"lifecycle": None},
            {"lifecycle": "gone"},
            {"organization_id": "00000000-0000-4000-8000-000000000001"},
            {"name": "same-for-all"},
            {"attrs": {}},
            {"attrs": {"Bad Code": 1}},
            {"product_model_id": "00000000-0000-4000-8000-000000000001"},
        ):
            reply = await api("POST", "/bulk/cis/update", body={"ids": [e.alpha_app], "changes": changes})
            assert reply.status == 422, (changes, reply.body)

    run(Settings(database_url=database), scenario)


# --- AC: apply writes all or nothing, in one change set with the reason ----------------------------------------------


def test_apply_changes_every_item_in_one_change_set_with_the_reason_and_keeps_it_in_the_api_log(database: str) -> None:
    e = build(database)
    ids = [e.alpha_app, e.alpha_inst]
    changes = {"lifecycle": "maintenance", "criticality": "high", "attrs": {"ha_mode": "cluster"}}
    # alpha-app is an application: it has no attribute ha_mode, so only the instance takes it.
    only_inst = {"lifecycle": "maintenance", "criticality": "high"}

    async def scenario(api: Client) -> dict[str, object]:
        refused = ok(await api("POST", "/bulk/cis/update", body={"ids": ids, "changes": changes}))
        assert refused["refused_count"] == 1
        assert "does not define attribute(s): ha_mode" in str(by_name(refused, "refused")["alpha-app"]["reason"])
        preview = ok(await api("POST", "/bulk/cis/update", body={"ids": ids, "changes": only_inst}))
        assert preview["refused_count"] == 0
        body = {"ids": ids, "changes": only_inst, "expected_count": 2, "expected_token": preview["token"]}
        no_reason = await api("POST", "/bulk/cis/update?apply=true", body=body, headers={"X-Actor": "olga"})
        assert no_reason.status == 422, no_reason.body
        no_count = await api(
            "POST", "/bulk/cis/update?apply=true", body={"ids": ids, "changes": only_inst}, headers=REASON
        )
        assert no_count.status == 422, no_count.body
        assert {v[0] for v in items(database, *ids).values()} == {"active"}
        done = ok(await api("POST", "/bulk/cis/update?apply=true", body=body, headers=REASON))
        # The instance alone takes the attribute, in another call.
        one = {"ids": [e.alpha_inst], "changes": {"attrs": {"ha_mode": "cluster"}}, "expected_count": 1}
        ok(await api("POST", "/bulk/cis/update?apply=true", body=one, headers=REASON))
        await api.flush()
        return done

    done = run_app(Settings(database_url=database), scenario)
    assert done["updated"] == 2 and done["unchanged"] == 0
    change = done["change_set_id"]
    now = items(database, *ids)
    assert now[e.alpha_app][:2] == ("maintenance", "high")
    assert now[e.alpha_inst][:3] == ("maintenance", "high", {"ha_mode": "cluster"})
    with psycopg.connect(database) as conn:
        assert conn.execute(b"select reason, actor from cmdb.change_set where id = %s", (change,)).fetchone() == (
            "move the alpha items to maintenance",
            "olga",
        )
        assert conn.execute(
            b"select count(*), count(distinct ci_id) from cmdb.ci_history where change_set_id = %s", (change,)
        ).fetchone() == (2, 2)
        # An edit by hand is a claim of `manual` on each changed field: the lock.
        claims = conn.execute(
            b"select x.ci_id::text, x.attr from recon.ci_attr_claim x join recon.source s on s.id = x.source_id "
            b"where s.kind = 'manual' and x.change_set_id = %s",
            (change,),
        ).fetchall()
        assert set(claims) == {(i, f) for i in ids for f in ("lifecycle", "criticality")}
    calls = logged(database, "route = '/bulk/cis/update' and status = 200 and change_set_id is not null")
    assert change in [c["change_set_id"] for c in calls]


def test_apply_by_query_changes_every_result_and_skips_items_that_have_the_values(database: str) -> None:
    e = build(database)
    owner_sql(database, b"update cmdb.ci set criticality = 'low' where id = %s", e.alpha_app2)
    changes = {"criticality": "low"}

    async def scenario(api: Api) -> dict[str, object]:
        preview = ok(await api("POST", "/bulk/cis/update", body={"query": ALPHA_APPS, "changes": changes}))
        assert preview["count"] == 2 and preview["changed_count"] == 1 and preview["unchanged_count"] == 1
        past = {"query": {**ALPHA_APPS, "at": "2020-01-01T00:00:00Z"}, "changes": changes}
        assert (await api("POST", "/bulk/cis/update", body=past)).status == 422
        body = {"query": ALPHA_APPS, "changes": changes, "expected_count": 2, "expected_token": preview["token"]}
        return ok(await api("POST", "/bulk/cis/update?apply=true", body=body, headers=REASON))

    before = items(database, e.alpha_app2)[e.alpha_app2]
    done = run(Settings(database_url=database), scenario)
    assert done["updated"] == 1 and done["unchanged"] == 1
    assert items(database, e.alpha_app)[e.alpha_app][1] == "low"
    assert items(database, e.alpha_app2)[e.alpha_app2] == before, "an item that has the values is not written"
    # Emptying: null removes the criticality.
    body = {"ids": [e.alpha_app], "changes": {"criticality": None}, "expected_count": 1}

    async def empty(api: Api) -> None:
        ok(await api("POST", "/bulk/cis/update?apply=true", body=body, headers=REASON))

    run(Settings(database_url=database), empty)
    assert items(database, e.alpha_app)[e.alpha_app][1] is None


# --- AC: a row the caller may not change cancels the whole call ------------------------------------------------------


def test_an_item_the_caller_may_not_change_cancels_the_whole_call_and_the_preview_names_it(
    database: str, key: TestKey
) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")  # writes Alpha Retail; reads the IT servers
    ids = [e.alpha_app, e.it_esx]
    changes = {"criticality": "critical"}

    async def scenario(api: Api) -> None:
        preview = ok(await api("POST", "/bulk/cis/update", token=alma, body={"ids": ids, "changes": changes}))
        assert preview["count"] == 2 and preview["refused_count"] == 1
        refused = by_name(preview, "refused")
        assert list(refused) == ["it-esx"] and refused["it-esx"]["class"] == "server"
        body = {"ids": ids, "changes": changes, "expected_count": 2, "expected_token": preview["token"]}
        refused_call = await api("POST", "/bulk/cis/update?apply=true", token=alma, body=body, headers=REASON)
        assert refused_call.status == 403, refused_call.body
        assert set(items(database, *ids)[i][1] for i in ids) == {None}
        # Without the server, the call goes through.
        body = {"ids": [e.alpha_app], "changes": changes, "expected_count": 1}
        ok(await api("POST", "/bulk/cis/update?apply=true", token=alma, body=body, headers=REASON))

    run(oidc(database), scenario, FakeIssuer([key]))
    assert items(database, e.alpha_app)[e.alpha_app][1] == "critical"
    assert items(database, e.it_esx)[e.it_esx][1] is None

    # By SQL as cairn_scoped, the trigger refuses the server, and nothing of the set is changed.
    with psycopg.connect(database) as conn:
        conn.execute(
            b"select cmdb.begin_change('alma', 'by sql', null, null, 'api', 'sub-alma', array['product-owner'])"
        )
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(
                b"select cmdb.bulk_update(%s::uuid[], null, %s, 2, null)",
                ([e.alpha_app2, e.it_esx], Jsonb({"criticality": "low"})),
            )
        assert refused.value.sqlstate == "CMD03"
    assert items(database, e.alpha_app2)[e.alpha_app2][1] is None


def test_a_lifecycle_change_the_rules_refuse_and_a_wrong_value_cancel_the_call(database: str) -> None:
    e = build(database)
    owner_sql(database, b"update cmdb.ci set lifecycle = 'retired' where id = %s", e.alpha_app2)
    # Applications may go from active to maintenance only.
    owner_sql(
        database,
        b"insert into metamodel.lifecycle_transition (class_id, from_state, to_state) "
        b"select id, 'active', 'maintenance' from cmdb.ci_class where code = 'application'",
    )
    srv = server(database, "srv-typed", e.it, cpu_count=4)

    async def scenario(api: Api) -> None:
        body = {"ids": [e.alpha_app, e.alpha_app2], "changes": {"lifecycle": "maintenance"}}
        preview = ok(await api("POST", "/bulk/cis/update", body=body))
        refused = by_name(preview, "refused")
        assert list(refused) == ["alpha-app2"]
        assert "the lifecycle cannot go from Retired to Maintenance" in str(refused["alpha-app2"]["reason"])
        apply = {**body, "expected_count": 2, "expected_token": preview["token"]}
        reply = await api("POST", "/bulk/cis/update?apply=true", body=apply, headers=REASON)
        assert reply.status == 422 and "lifecycle cannot go" in json.dumps(reply.body), reply.body
        typed = {"ids": [srv], "changes": {"attrs": {"cpu_count": "many", "fqdn": None}}}
        wrong = ok(await api("POST", "/bulk/cis/update", body=typed))
        assert "wrong value type for attribute(s): cpu_count (expected int)" in str(
            by_name(wrong, "refused")["srv-typed"]["reason"]
        )
        reply = await api("POST", "/bulk/cis/update?apply=true", body={**typed, "expected_count": 1}, headers=REASON)
        assert reply.status == 422, reply.body

    run(Settings(database_url=database), scenario)
    assert items(database, e.alpha_app)[e.alpha_app][0] == "active"
    assert items(database, srv)[srv][2] == {"cpu_count": 4}


# --- AC: a field managed by a source is refused; the lock warning shows ----------------------------------------------


def test_a_field_managed_by_a_source_is_refused_and_the_preview_counts_the_locks(database: str) -> None:
    e = build(database)
    managed = server(database, "srv-managed", e.it, cpu_count=8)
    plain = server(database, "srv-plain", e.it, cpu_count=8)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup', 'test data')")
        conn.execute(
            b"insert into recon.source (code, label, kind, org_id) values ('vc', 'vCenter', 'push', %s)", (e.it,)
        )
        conn.execute(
            b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value) "
            b"select %s, 'attr:cpu_count', s.id, '8' from recon.source s where s.code = 'vc'",
            (managed,),
        )
        # vCenter wins over edits by hand for the CPU count of servers.
        conn.execute(
            b"insert into recon.recon_rule (class_code, attr, source_id, priority) "
            b"select 'server', 'attr:cpu_count', s.id, 200 from recon.source s where s.code = 'manual'"
        )
    before = writes(database)
    changes = {"attrs": {"cpu_count": 16}}

    async def scenario(api: Api) -> None:
        preview = ok(await api("POST", "/bulk/cis/update", body={"ids": [managed, plain], "changes": changes}))
        refused = by_name(preview, "refused")
        assert list(refused) == ["srv-managed"]
        assert "is managed by the source vCenter" in str(refused["srv-managed"]["reason"])
        assert preview["locks"] == {"items": 2, "sourced": 0}
        apply = {"ids": [managed, plain], "changes": changes, "expected_count": 2}
        reply = await api("POST", "/bulk/cis/update?apply=true", body=apply, headers=REASON)
        assert reply.status == 422 and "managed by the source" in json.dumps(reply.body), reply.body
        assert writes(database) == before, "nothing was written"
        # Without the rule, an edit by hand wins: the change locks the field against vCenter, and the preview says so.
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('setup', 'test data')")
            conn.execute(b"delete from recon.recon_rule")
        alone = ok(await api("POST", "/bulk/cis/update", body={"ids": [managed, plain], "changes": changes}))
        assert alone["refused_count"] == 0 and alone["locks"] == {"items": 2, "sourced": 1}

    run(Settings(database_url=database), scenario)
    assert items(database, managed)[managed][2] == {"cpu_count": 8}


# --- AC: a set changed between the preview and the apply gives 409 ---------------------------------------------------


def test_a_set_that_changed_since_the_preview_gives_409_and_changes_nothing(database: str) -> None:
    e = build(database)
    changes = {"criticality": "medium"}

    async def scenario(api: Api) -> None:
        by_ids = ok(
            await api("POST", "/bulk/cis/update", body={"ids": [e.alpha_app, e.alpha_app2], "changes": changes})
        )
        by_query = ok(await api("POST", "/bulk/cis/update", body={"query": ALPHA_APPS, "changes": changes}))
        assert by_ids["count"] == by_query["count"] == 2
        # Someone deletes alpha-app2 and adds alpha-app3: the same count, another set.
        assert (await api("DELETE", f"/cis/{e.alpha_app2}", headers=REASON)).status == 204
        body = {"class": "application", "name": "alpha-app3", "organization_id": e.retail}
        ok(await api("POST", "/cis", body=body, headers=REASON), 201)
        for body in (
            {"ids": [e.alpha_app, e.alpha_app2], "changes": changes, "expected_count": 2},
            {"query": ALPHA_APPS, "changes": changes, "expected_count": 2, "expected_token": by_query["token"]},
            {"query": ALPHA_APPS, "changes": changes, "expected_count": 1},
        ):
            changed = await api("POST", "/bulk/cis/update?apply=true", body=body, headers=REASON)
            assert changed.status == 409, (body, changed.body)

    run(Settings(database_url=database), scenario)
    assert scalar(database, "select count(*) from cmdb.ci where criticality is not null") == 0


# --- AC: nothing of other organizations ------------------------------------------------------------------------------


def test_a_scoped_preview_shows_nothing_of_the_items_of_other_organizations(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        changes = {"criticality": "high", "organization_id": e.retail}
        hidden = await api(
            "POST", "/bulk/cis/update", token=alma, body={"ids": [e.zeta_app, e.alpha_moved], "changes": changes}
        )
        body = ok(hidden)
        assert body["missing"] == [e.zeta_app] and body["count"] == 1
        assert_no_leak(e, "bulk update preview with a hidden id", Answer(200, {}, {**body, "missing": []}))
        by_query = await api(
            "POST", "/bulk/cis/update", token=alma, body={"query": {"v": 1, "class": "application"}, "changes": changes}
        )
        assert_no_leak(e, "bulk update preview by query", by_query)
        # An organization alma may not read is unknown to her.
        other = {"ids": [e.alpha_app], "changes": {"organization_id": e.health}}
        assert (await api("POST", "/bulk/cis/update", token=alma, body=other)).status == 422
        done = ok(
            await api(
                "POST",
                "/bulk/cis/update?apply=true",
                token=alma,
                body={"ids": [e.zeta_app], "changes": changes, "expected_count": 0},
                headers=REASON,
            )
        )
        assert done["updated"] == 0

    run(oidc(database), scenario, FakeIssuer([key]))
    assert items(database, e.zeta_app)[e.zeta_app][1] is None


# --- The organization: preview and apply ---------------------------------------------------------------------------


def test_moving_items_to_another_organization_names_the_target_and_checks_its_write_access(
    database: str, key: TestKey
) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")  # writes Alpha Retail; reads IT Shared (shared), may not write it
    ids = [e.alpha_app, e.alpha_app2]
    move = {"organization_id": e.it}

    async def scoped(api: Api) -> None:
        preview = ok(await api("POST", "/bulk/cis/update", token=alma, body={"ids": ids, "changes": move}))
        assert preview["refused_count"] == 2
        assert "no write access to the organization you chose" in str(
            by_name(preview, "refused")["alpha-app"]["reason"]
        )
        body = {"ids": ids, "changes": move, "expected_count": 2, "expected_token": preview["token"]}
        refused = await api("POST", "/bulk/cis/update?apply=true", token=alma, body=body, headers=REASON)
        assert refused.status == 403, refused.body

    run(oidc(database), scoped, FakeIssuer([key]))
    assert scalar(database, "select count(*) from cmdb.ci where id = any (%s::uuid[]) and org_id = %s", ids, e.it) == 0

    async def owner(api: Api) -> dict[str, object]:
        preview = ok(await api("POST", "/bulk/cis/update", body={"ids": ids, "changes": move}))
        assert preview["refused_count"] == 0 and preview["changed_count"] == 2
        assert changes_of(by_name(preview)["alpha-app"]) == {"organization": ("Alpha Retail", "IT Shared")}
        body = {"ids": ids, "changes": move, "expected_count": 2, "expected_token": preview["token"]}
        return ok(await api("POST", "/bulk/cis/update?apply=true", body=body, headers=REASON))

    done = run(Settings(database_url=database), owner)
    assert done["updated"] == 2
    with psycopg.connect(database) as conn:
        moved = conn.execute(
            b"select count(*) from cmdb.ci where id = any (%s::uuid[]) and org_id = %s", (ids, e.it)
        ).fetchone()
        assert moved == (2,)
        claims = conn.execute(
            b"select count(*) from recon.ci_attr_claim x join recon.source s on s.id = x.source_id "
            b"where s.kind = 'manual' and x.attr = 'organization' and x.change_set_id = %s",
            (done["change_set_id"],),
        ).fetchone()
        assert claims == (2,)


# --- The functions ---------------------------------------------------------------------------------------------------


def test_the_functions_run_as_the_caller_and_the_preview_is_stable(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select p.oid::regprocedure::text, p.prosecdef, p.provolatile from pg_proc p "
            b"where p.proname in ('update_preview', 'bulk_update', 'update_items_json', 'bulk_update_set', "
            b"'bulk_update_row', 'bulk_value_text', 'source_claims')"
        ).fetchall()
    found = {str(r[0]): (r[1], r[2]) for r in rows}
    assert len(found) == 7
    assert not any(definer for definer, _ in found.values())
    assert found["cmdb.update_preview(uuid[],jsonb,jsonb)"][1] == "s"
    assert found["cmdb.update_items_json(uuid[],jsonb)"][1] == "s"
    assert found["recon.source_claims(uuid[],text[])"][1] == "s"
    assert found["cmdb.bulk_update(uuid[],jsonb,jsonb,integer,text)"][1] == "v"


# --- The time of a preview and a change of 2,000 items on the large seed (docs/data-access.md rule 7) ----------------

BULK_SECONDS = 20.0  # about 3 times what a developer machine measures (PostgreSQL 16)


@pytest.mark.xdist_group("scale")
def test_a_preview_and_a_change_of_2000_items_on_the_large_seed(postgres: Postgres) -> None:
    """Set CAIRN_BULK_TIMES to a file name to keep the times."""
    url = _new_database(postgres, "bulk_update_large")
    assert demo.load(url, large=True) >= 5_000
    changes = Jsonb({"criticality": "medium", "lifecycle": "maintenance"})
    with psycopg.connect(url) as conn:
        found = conn.execute(
            b"select array_agg(id order by name) from (select id, name from cmdb.ci where name like 'demo-big-%%' "
            b"and deleted_at is null order by name limit 2000) x"
        ).fetchone()
        assert found is not None
        ids = found[0]
        assert len(ids) == 2000
        start = time.perf_counter()
        preview = conn.execute(b"select cmdb.update_preview(%s, null, %s)", (ids, changes)).fetchone()
        preview_s = time.perf_counter() - start
        assert preview is not None and preview[0]["count"] == 2000
        conn.execute(b"select cmdb.begin_change('tester', 'large bulk change', null, null, 'api')")
        start = time.perf_counter()
        done = conn.execute(
            b"select cmdb.bulk_update(%s, null, %s, 2000, %s)", (ids, changes, preview[0]["token"])
        ).fetchone()
        update_s = time.perf_counter() - start
        assert done is not None
        assert done[0]["updated"] == preview[0]["changed_count"] > 0
    out = os.environ.get("CAIRN_BULK_TIMES")
    if out:
        Path(out).write_text(f"preview {preview_s:.2f} s\nupdate {update_s:.2f} s\n", encoding="utf-8")
    assert preview_s < BULK_SECONDS and update_s < BULK_SECONDS, (preview_s, update_s)
