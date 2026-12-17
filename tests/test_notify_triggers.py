"""Phase 7, step 6: triggers with a scope and a condition (roadmap 7.2, part 3; migration 0084; ADR 0072).

- A trigger is saved with its origins, class and condition (a `where` of the filter engine); a condition or a class
  that does not fit the model is refused (422, the place named); every change is a version with the actor.
- Tenancy: a trigger scoped to unit A never gets an event of unit B, nor of the shared organization outside its
  subtree; a trigger with no organization gets every one.
- The condition "criticality is high" keeps only those items; a `ci.deleted` is tested on its type, organization and
  class only.
- The class keeps its subclasses; the origins keep only the changes from them.
- A trigger whose condition no longer fits the model (its attribute removed) is "Needs a fix" and skipped; the other
  triggers of the pass go on; a fixed condition makes it ok again.
- Volume guard: with no enabled trigger for `sync`, a sync change makes no event; with one, it does.
- A delivery holds at most 100 events (250 events: 100, 100, 50).

`listen_to_everything` is the helper of the older notify tests: since this step an event is built only when an
enabled trigger listens to it.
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

from cairn.config import Settings
from cairn.jobs import worker
from cairn.notify.events import EVENT_TYPES
from test_auth import Answer, Api, as_dict, run
from test_tenancy_rls import Estate, _new_database, build

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "trigger test"}
HOOK_URL = "https://other.example/hooks/t0k3n"
HIGH = {"field": "criticality", "op": "eq", "value": "high"}


def listen_to_everything(url: str, origins: tuple[str, ...] = ("ui", "api", "csv", "job")) -> None:
    """An enabled trigger that listens to every type of event from these origins, on a webhook that is off: the
    collector builds every event (the volume guard of migration 0084), and no delivery is made."""
    code = "listen-" + "-".join(origins)
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('test-setup', 'listen to every event')")
        conn.execute(
            b"insert into notify.webhook (code, name, url, secret_name, enabled, created_by, updated_by) "
            b"values (%s, 'Listen to everything', 'https://listen.example/all', 'listen-secret', false, '', '')",
            (code,),
        )
        conn.execute(
            b"insert into notify.trigger (code, name, event_types, origins, webhook_id, created_by, updated_by, "
            b"change_set_id) select w.code, 'Listen to everything', %s, %s, w.id, '', '', 0 "
            b"from notify.webhook w where w.code = %s",
            (list(EVENT_TYPES), list(origins), code),
        )
        conn.execute(b"update cmdb.change_set set events_pending = false where id = cmdb.current_change_set()")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "notify_tr")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def settings(url: str) -> Settings:
    return Settings(database_url=url, webhook_allowed_hosts=("other.example",))


def sql(url: str, query: bytes, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(query, params).fetchall()


def collect(url: str) -> dict[str, object]:
    return as_dict(sql(url, b"select notify.collect(100000)")[0][0])


def estate(url: str) -> Estate:
    """The estate of tests/test_tenancy_rls.py, its change sets read already, and the webhook `hook` (no trigger)."""
    e = build(url, isolated=False)
    collect(url)

    async def scenario(api: Api) -> None:
        body = {"code": "hook", "name": "Hook", "url": HOOK_URL, "secret_name": "hook-secret"}
        ok(await api("POST", "/webhooks", body=body, headers=ADMIN), 201)

    run(settings(url), scenario)
    return e


def add_trigger(url: str, code: str, **fields: object) -> dict[str, object]:
    body: dict[str, object] = {"code": code, "name": f"Trigger {code}", "event_types": ["ci.created"],
                               "webhook": "hook", **fields}  # fmt: skip

    async def scenario(api: Api) -> dict[str, object]:
        return ok(await api("POST", "/triggers", body=body, headers=ADMIN), 201)

    return run(settings(url), scenario)


def add_items(url: str, *items: tuple[str, str, str, str | None]) -> dict[str, str]:
    """Items (name, organization, class, criticality) through the API; their ids by name."""
    made: dict[str, str] = {}

    async def scenario(api: Api) -> None:
        for name, org, cls, crit in items:
            body: dict[str, object] = {"class": cls, "name": name, "organization_id": org, "lifecycle": "active"}
            if crit:
                body["criticality"] = crit
            made[name] = str(ok(await api("POST", "/cis", body=body, headers=ADMIN), 201)["id"])

    run(Settings(database_url=url), scenario)
    return made


def delivered(url: str, trigger: str) -> list[str]:
    """The names of the items of the events delivered to a trigger, in order."""
    rows = sql(
        url,
        b"select e.subject_name from notify.delivery d join notify.trigger t on t.id = d.trigger_id "
        b"cross join unnest(d.event_ids) x(id) join notify.event e on e.id = x.id where t.code = %s order by e.id",
        trigger,
    )
    return [str(r[0]) for r in rows]


def orgs_of(url: str, trigger: str) -> set[str]:
    rows = sql(url, b"select d.org_id::text from notify.delivery d join notify.trigger t on t.id = d.trigger_id "
                    b"where t.code = %s", trigger)  # fmt: skip
    return {str(r[0]) for r in rows}


# --- Saving ----------------------------------------------------------------------------------------------------------


def test_a_trigger_is_saved_with_its_origins_class_and_condition_and_checked(database: str) -> None:
    e = estate(database)

    async def scenario(api: Api) -> None:
        body = {"code": "apps-high", "name": "Critical applications", "event_types": ["ci.updated", "ci.created"],
                "organization_id": e.retail, "class_code": "application", "condition": HIGH,
                "webhook": "hook"}  # fmt: skip
        made = ok(await api("POST", "/triggers", body=body, headers=ADMIN), 201)
        assert made["origins"] == ["api", "csv", "job", "ui"]  # every origin but sync, by default
        assert made["class_code"] == "application" and made["class_label"]
        assert made["condition"] == HIGH and made["state"] == "ok" and made["problem"] is None
        assert made["event_types"] == ["ci.created", "ci.updated"]
        for bad, word in (
            ({"condition": {"field": "attr:no_such_thing", "op": "is_set"}}, "no_such_thing"),
            ({"condition": {"field": "criticality", "op": "eq", "value": "huge"}}, "where"),
            ({"class_code": "no_such_class"}, "class"),
            ({"origins": ["webhook"]}, ""),
            ({"origins": []}, ""),
        ):
            reply = await api("POST", "/triggers", body={**body, "code": "bad", **bad}, headers=ADMIN)
            assert reply.status == 422, (bad, reply.body)
            assert word in json.dumps(reply.body), (bad, reply.body)
        changed = ok(await api("PATCH", "/triggers/apps-high",
                               body={"origins": ["sync", "ui"], "class_code": None, "condition": None,
                                     "row_version": 1}, headers=ADMIN))  # fmt: skip
        assert changed["origins"] == ["sync", "ui"] and changed["class_code"] is None and changed["condition"] is None
        refused = await api("PATCH", "/triggers/apps-high", body={"condition": {"field": "attr:nope", "op": "is_set"}},
                            headers=ADMIN)  # fmt: skip
        assert refused.status == 422
        one = ok(await api("GET", "/triggers/apps-high"))
        assert one["row_version"] == 2 and one["condition"] is None
        listed = ok(await api("GET", "/triggers"))
        assert "apps-high" in {x["code"] for x in listed["items"]}  # type: ignore[union-attr]

    run(settings(database), scenario)
    versions = sql(database, b"select op, actor, snapshot from notify.history where kind = 'trigger' "
                             b"and code = 'apps-high' order by id")  # fmt: skip
    assert [(v[0], v[1]) for v in versions] == [("insert", "olga"), ("update", "olga")]
    first = as_dict(versions[0][2])
    assert first["condition"] == HIGH and first["class_code"] == "application"
    assert as_dict(versions[1][2])["origins"] == ["sync", "ui"]


# --- Tenancy ---------------------------------------------------------------------------------------------------------


def test_a_trigger_of_unit_a_never_gets_an_event_of_unit_b_nor_of_the_shared_organization(database: str) -> None:
    e = estate(database)
    add_trigger(database, "unit-a", organization_id=e.retail)
    add_trigger(database, "group", organization_id=e.group)
    add_trigger(database, "every")
    add_items(database, ("tr-a-1", e.retail, "application", None), ("tr-b-1", e.health, "application", None),
              ("tr-shared-1", e.it, "application", None), ("tr-a-2", e.retail, "application", None))  # fmt: skip
    collect(database)
    assert delivered(database, "unit-a") == ["tr-a-1", "tr-a-2"]
    assert orgs_of(database, "unit-a") == {e.retail}
    # The group holds the three units: shared or not, they are in its subtree.
    assert orgs_of(database, "group") == {e.retail, e.health, e.it}
    assert sorted(delivered(database, "every")) == ["tr-a-1", "tr-a-2", "tr-b-1", "tr-shared-1"]


# --- The condition, the class, the origins ---------------------------------------------------------------------------


def test_a_condition_keeps_only_the_items_that_fit_it_and_ci_deleted_is_not_tested(database: str) -> None:
    e = estate(database)
    add_trigger(database, "high", event_types=["ci.created", "ci.updated", "ci.deleted"], condition=HIGH)
    made = add_items(database, ("tr-high", e.retail, "application", "high"), ("tr-low", e.retail, "application", "low"),
                     ("tr-none", e.retail, "application", None))  # fmt: skip
    collect(database)
    assert delivered(database, "high") == ["tr-high"]

    async def change(api: Api) -> None:
        ok(await api("PATCH", f"/cis/{made['tr-low']}", body={"criticality": "high"}, headers=ADMIN))
        ok(await api("PATCH", f"/cis/{made['tr-high']}", body={"criticality": "low"}, headers=ADMIN))
        assert (await api("DELETE", f"/cis/{made['tr-none']}", headers=ADMIN)).status in (200, 204)

    run(Settings(database_url=database), change)
    collect(database)
    # tr-low is high now: its update is sent; tr-high is low now: its update is not; the delete of tr-none (never high)
    # is sent, as a deleted item has no values to test.
    assert delivered(database, "high") == ["tr-high", "tr-low", "tr-none"]
    types = sql(database, b"select e.type from notify.delivery d cross join unnest(d.event_ids) x(id) "
                          b"join notify.event e on e.id = x.id order by e.id")  # fmt: skip
    assert [t[0] for t in types] == ["ci.created", "ci.updated", "ci.deleted"]


def test_the_class_keeps_its_subclasses_and_the_origins_keep_their_changes(database: str) -> None:
    e = estate(database)

    async def subclass(api: Api) -> None:
        body = {"code": "tr_blade", "label": "Blade", "parent": "server"}
        ok(await api("POST", "/metamodel/classes", body=body, headers=ADMIN), 201)

    run(Settings(database_url=database), subclass)
    add_trigger(database, "servers", class_code="server")
    add_trigger(database, "from-csv", origins=["csv"])
    add_items(database, ("tr-srv", e.retail, "server", None), ("tr-sub", e.retail, "tr_blade", None),
              ("tr-app", e.retail, "application", None))  # fmt: skip
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('importer', 'a csv file', null, null, 'csv')")
        conn.execute(b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, 'tr-csv', 'active', %s "
                     b"from cmdb.ci_class k where k.code = 'application'", (e.retail,))  # fmt: skip
    collect(database)
    assert delivered(database, "servers") == ["tr-srv", "tr-sub"]
    assert delivered(database, "from-csv") == ["tr-csv"]


# --- Needs a fix -----------------------------------------------------------------------------------------------------


def test_a_condition_that_no_longer_fits_the_model_needs_a_fix_and_is_skipped(database: str) -> None:
    e = estate(database)

    async def attribute(api: Api) -> None:
        body = {"code": "tr_slot", "label": "Slot", "data_type": "string"}
        ok(await api("POST", "/metamodel/classes/application/attributes", body=body, headers=ADMIN), 201)

    run(Settings(database_url=database), attribute)
    add_trigger(database, "slot", class_code="application", condition={"field": "attr:tr_slot", "op": "is_set"})
    add_trigger(database, "fine")
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        conn.execute(b"delete from cmdb.attr_def where code = 'tr_slot'")
        conn.execute(b"update cmdb.change_set set events_pending = false where id = cmdb.current_change_set()")
    add_items(database, ("tr-one", e.retail, "application", None))
    done = collect(database)
    assert done["events"] == 1  # the pass did not fail
    assert delivered(database, "fine") == ["tr-one"] and delivered(database, "slot") == []
    state = sql(database, b"select state, problem, row_version from notify.trigger where code = 'slot'")[0]
    assert state[0] == "needs_fix" and "tr_slot" in str(state[1]) and state[2] == 1
    # The bookkeeping of the pass is not a version.
    assert sql(database, b"select count(*) from notify.history where code = 'slot'") == [(1,)]

    async def read_and_fix(api: Api) -> None:
        one = ok(await api("GET", "/triggers/slot"))
        assert one["state"] == "needs_fix" and "tr_slot" in str(one["problem"])
        # Only the pass sets the state.
        fixed = ok(await api("PATCH", "/triggers/slot", body={"condition": {"field": "name", "op": "is_set"}},
                             headers=ADMIN))  # fmt: skip
        assert fixed["state"] == "ok" and fixed["problem"] is None

    run(settings(database), read_and_fix)
    add_items(database, ("tr-two", e.retail, "application", None))
    collect(database)
    assert delivered(database, "slot") == ["tr-two"]
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as refused:
        conn.execute(b"select cmdb.begin_change('olga')")
        conn.execute(b"update notify.trigger set state = 'needs_fix', problem = 'x' where code = 'slot'")
    assert refused.value.sqlstate == "CMD03"


def test_a_class_that_is_gone_needs_a_fix(database: str) -> None:
    e = estate(database)

    async def cls(api: Api) -> None:
        body = {"code": "tr_gadget", "label": "Gadget", "parent": "application"}
        ok(await api("POST", "/metamodel/classes", body=body, headers=ADMIN), 201)

    run(Settings(database_url=database), cls)
    add_trigger(database, "gadgets", class_code="tr_gadget")

    async def gone(api: Api) -> None:
        assert (await api("DELETE", "/metamodel/classes/tr_gadget", headers=ADMIN)).status == 204

    run(Settings(database_url=database), gone)
    add_items(database, ("tr-app", e.retail, "application", None))
    collect(database)
    assert sql(database, b"select state from notify.trigger where code = 'gadgets'") == [("needs_fix",)]


def _break_the_condition_statement(url: str, sqlstate: str) -> None:
    """Test only: the statement of a condition (mode `ids` of cmdb.filter_sql) raises this SQLSTATE. The check on save
    (mode `page`) is unchanged."""
    with psycopg.connect(url) as conn:
        conn.execute(b"alter function cmdb.filter_sql(jsonb, text) rename to tr_real_filter_sql")
        conn.execute(
            f"""create function public.tr_fail() returns uuid language plpgsql as $f$
begin raise exception 'forced by the test' using errcode = '{sqlstate}'; end $f$""".encode()
        )
        conn.execute(
            b"create function cmdb.filter_sql(p_query jsonb, p_mode text default 'page') returns text "
            b"language sql stable as $f$ select case when p_mode = 'ids' then 'select public.tr_fail() as id' "
            b"else cmdb.tr_real_filter_sql(p_query, p_mode) end $f$"
        )


def _mend_the_condition_statement(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"drop function cmdb.filter_sql(jsonb, text)")
        conn.execute(b"alter function cmdb.tr_real_filter_sql(jsonb, text) rename to filter_sql")
        conn.execute(b"drop function public.tr_fail()")


@pytest.mark.parametrize("sqlstate", ["40001", "40P01", "53200", "57014", "58030", "XX000"])
def test_an_error_that_is_not_the_fault_of_the_condition_fails_the_pass_and_the_next_pass_tries_again(
    database: str, sqlstate: str
) -> None:
    e = estate(database)
    add_trigger(database, "high", condition=HIGH)
    add_trigger(database, "fine")
    add_items(database, ("tr-high", e.retail, "application", "high"))
    pending = b"select array_agg(id order by id) from cmdb.change_set where events_pending"
    before = sql(database, pending)
    assert before[0][0]
    _break_the_condition_statement(database, sqlstate)
    with pytest.raises(psycopg.Error) as failed:
        collect(database)
    assert failed.value.sqlstate == sqlstate
    # The whole pass rolled back: the change sets are still pending, no event, no delivery, the trigger is not marked.
    assert sql(database, pending) == before
    assert sql(database, b"select count(*) from notify.event") == [(0,)]
    assert sql(database, b"select count(*) from notify.delivery") == [(0,)]
    assert sql(database, b"select state, problem from notify.trigger where code = 'high'") == [("ok", None)]
    _mend_the_condition_statement(database)
    assert collect(database)["events"] == 1
    assert delivered(database, "high") == ["tr-high"] and delivered(database, "fine") == ["tr-high"]


def test_a_data_error_in_the_condition_statement_needs_a_fix_and_the_pass_goes_on(database: str) -> None:
    e = estate(database)
    add_trigger(database, "high", condition=HIGH)
    add_trigger(database, "fine")
    add_items(database, ("tr-high", e.retail, "application", "high"))
    _break_the_condition_statement(database, "22012")
    assert collect(database)["events"] == 1
    assert delivered(database, "fine") == ["tr-high"] and delivered(database, "high") == []
    assert sql(database, b"select state, problem from notify.trigger where code = 'high'") == [
        ("needs_fix", "the condition could not run (error 22012)")
    ]


def test_the_pass_never_overwrites_a_fix_saved_at_the_same_time(database: str) -> None:
    """The pass reads the broken trigger, then waits on the row lock of an administrator who fixes it; when the fix
    is committed, the row_version is not the one the pass read and the pass leaves the state alone."""
    e = estate(database)

    async def attribute(api: Api) -> None:
        body = {"code": "tr_slot", "label": "Slot", "data_type": "string"}
        ok(await api("POST", "/metamodel/classes/application/attributes", body=body, headers=ADMIN), 201)

    run(Settings(database_url=database), attribute)
    add_trigger(database, "slot", class_code="application", condition={"field": "attr:tr_slot", "op": "is_set"})
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        conn.execute(b"delete from cmdb.attr_def where code = 'tr_slot'")
        conn.execute(b"update cmdb.change_set set events_pending = false where id = cmdb.current_change_set()")
    add_items(database, ("tr-one", e.retail, "application", None))
    with psycopg.connect(database) as admin, psycopg.connect(database) as worker_conn:
        admin.execute(b"select cmdb.begin_change('olga')")
        admin.execute(b"update notify.trigger set condition = %s where code = 'slot'",
                      (Jsonb({"field": "name", "op": "is_set"}),))  # fmt: skip
        admin.execute(b"update cmdb.change_set set events_pending = false where id = cmdb.current_change_set()")
        pid = worker_conn.info.backend_pid
        result: dict[str, object] = {}

        def the_pass() -> None:
            try:
                result["done"] = worker_conn.execute(b"select notify.collect(100000)").fetchone()
                worker_conn.commit()
            except psycopg.Error as exc:  # pragma: no cover - shown by the assert below
                result["error"] = exc

        thread = threading.Thread(target=the_pass)
        thread.start()
        deadline = time.monotonic() + 30
        while True:  # the pass waits on the row lock of the administrator
            waiting = admin.execute(
                b"select wait_event_type from pg_stat_activity where pid = %s", (pid,)
            ).fetchone()  # fmt: skip
            if waiting is not None and waiting[0] == "Lock":
                break
            assert thread.is_alive() and time.monotonic() < deadline, result
            time.sleep(0.05)
        admin.commit()
        thread.join(30)
    assert "error" not in result, result
    state = sql(database, b"select state, problem, row_version from notify.trigger where code = 'slot'")[0]
    assert state == ("ok", None, 2)
    # The next pass reads the fixed trigger.
    add_items(database, ("tr-two", e.retail, "application", None))
    collect(database)
    assert delivered(database, "slot") == ["tr-two"]


def test_the_worker_command_with_a_bad_environment_leaves_the_logger_as_it_was(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CAIRN_DATABASE_URL", "postgresql://localhost/cairn")
    monkeypatch.setenv("CAIRN_LOG_LEVEL", "LOUD")
    handlers = list(worker.log.handlers)
    propagate = worker.log.propagate
    assert worker.main() == 2
    assert worker.log.propagate is propagate and worker.log.handlers == handlers
    assert "CAIRN_LOG_LEVEL" in capsys.readouterr().err


# --- Volume guard and batches ----------------------------------------------------------------------------------------


def test_with_no_enabled_trigger_for_sync_a_sync_change_makes_no_event(database: str) -> None:
    e = estate(database)
    add_trigger(database, "ui-only", event_types=["ci.created"])
    collect(database)
    statement = (
        b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', %s "
        b"from cmdb.ci_class k where k.code = 'application'"
    )
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('tanium', 'a sync run', null, null, 'sync')")
        conn.execute(statement, ("tr-synced", e.retail))
    assert collect(database) == {"changes": 1, "kept": 0, "events": 0, "by_type": {}}
    assert sql(database, b"select count(*) from cmdb.change_set where events_pending") == [(0,)]
    # Only the pairs a trigger listens to: a sync trigger of ci.deleted does not make the ci.created of a sync.
    add_trigger(database, "sync-deletes", event_types=["ci.deleted"], origins=["sync"])
    collect(database)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('tanium', 'a sync run', null, null, 'sync')")
        conn.execute(statement, ("tr-synced-2", e.retail))
    assert collect(database)["events"] == 0
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        conn.execute(b"update notify.trigger set origins = array['sync', 'ui'] where code = 'ui-only'")
        conn.execute(b"update cmdb.change_set set events_pending = false where id = cmdb.current_change_set()")
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('tanium', 'a sync run', null, null, 'sync')")
        conn.execute(statement, ("tr-synced-3", e.retail))
    assert collect(database)["by_type"] == {"ci.created": 1}
    # No enabled trigger at all: no event.
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        conn.execute(b"update notify.trigger set enabled = false")
        conn.execute(b"update cmdb.change_set set events_pending = false where id = cmdb.current_change_set()")
    add_items(database, ("tr-nothing", e.retail, "application", None))
    assert collect(database)["events"] == 0
    assert sql(database, b"select origins, types from notify.collect_rule()") == [([], [])]


def test_a_delivery_holds_at_most_100_events(database: str) -> None:
    e = estate(database)
    add_trigger(database, "many", condition={"field": "name", "op": "starts_with", "value": "tr-many-"})
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga', 'many items', null, null, 'api')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, 'tr-many-' || n, 'active', %s "
            b"from cmdb.ci_class k cross join generate_series(1, 250) n where k.code = 'application'",
            (e.retail,),
        )
    collect(database)
    sizes = sql(database, b"select cardinality(d.event_ids) from notify.delivery d join notify.trigger t "
                          b"on t.id = d.trigger_id where t.code = 'many' order by d.id")  # fmt: skip
    assert [s[0] for s in sizes] == [100, 100, 50]
    ordered = sql(database, b"select d.event_ids[1] from notify.delivery d order by d.id")
    assert [r[0] for r in ordered] == sorted(r[0] for r in ordered)
