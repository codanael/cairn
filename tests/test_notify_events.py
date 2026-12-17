"""Phase 7, step 4: events from change sets (roadmap 7.2, part 1; migration 0082; ADR 0070).

- Each change gives its event, with the organization of the item at that version: create, update, lifecycle change,
  delete, restore, move (`ci.moved` to the new organization, `ci.moved_out` with the old name to the old one), a
  relationship created and deleted (the organization of the source), a note, a web link, a file and a ticket link
  (the organization of the item). The actor, the origin and the change set come from the change set.
- A change set is collected once: two change sets that commit in the other order are both collected, and two
  collectors at once make no double. The flag is cleared, also for a change set that gives no event.
- Volume guard: a change of origin `sync` makes no event by default; with `sync` in the setting it does.
- `GET /events` lists them newest first with its filters and pages; the job `notify.pump` collects (one pass, called
  through the worker, no sleep), `notify.cleanup` deletes the old events; both are scheduled.
- Old change sets (before the migration) are not pending.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import hashlib
import json
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn.config import Settings
from cairn.jobs import worker
from cairn.jobs.registry import REGISTRY, Registry
from test_auth import Answer, Api, as_dict, run
from test_jobs import enqueue, job_row, with_worker
from test_tenancy_rls import ROOT, Estate, _new_database, build

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "notify events test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "notify_ev")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def collect(url: str, limit: int = 1000) -> dict[str, object]:
    """One pass of the collector, as the job runs it (the owner of the tables)."""
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select notify.collect(%s)", (limit,)).fetchone()
    assert row is not None
    return as_dict(row[0])


def events_after(url: str, last: int) -> list[dict[str, object]]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(b"select to_jsonb(e) from notify.event e where e.id > %s order by e.id", (last,)).fetchall()
    return [as_dict(r[0]) for r in rows]


def last_event(url: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select coalesce(max(id), 0) from notify.event").fetchone()
    assert row is not None
    return int(str(row[0]))


def pending(url: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select count(*) from cmdb.change_set where events_pending").fetchone()
    assert row is not None
    return int(str(row[0]))


def estate(url: str) -> Estate:
    """The estate of tests/test_tenancy_rls.py without the checks of scope, every change set already collected."""
    e = build(url, isolated=False)
    collect(url, 100_000)
    assert pending(url) == 0
    return e


def kinds(events: list[dict[str, object]]) -> list[tuple[object, object]]:
    return [(x["type"], x["org_id"]) for x in events]


def test_old_change_sets_are_not_pending_and_new_ones_are(database: str) -> None:
    with psycopg.connect(database) as conn:
        assert conn.execute(b"select count(*) from cmdb.change_set where events_pending").fetchone() == (0,)
        conn.execute(b"select cmdb.begin_change('olga', 'a new change')")
        assert conn.execute(
            b"select events_pending from cmdb.change_set where id = cmdb.current_change_set()"
        ).fetchone() == (True,)
        definition = conn.execute(
            b"select pg_get_expr(adbin, adrelid) from pg_attrdef d join pg_attribute a "
            b"on a.attrelid = d.adrelid and a.attnum = d.adnum "
            b"where d.adrelid = 'cmdb.change_set'::regclass and a.attname = 'events_pending'"
        ).fetchone()
    assert definition == ("true",)


def test_each_change_of_an_item_gives_its_event_with_the_organization_of_the_version(database: str) -> None:
    e = estate(database)
    start = last_event(database)
    made: dict[str, str] = {}

    async def scenario(api: Api) -> None:
        body = {"class": "application", "name": "ev-app", "organization_id": e.retail, "lifecycle": "active"}
        made["app"] = str(ok(await api("POST", "/cis", body=body, headers=ADMIN), 201)["id"])
        app = made["app"]
        ok(await api("PATCH", f"/cis/{app}", body={"name": "ev-app-2", "criticality": "high"}, headers=ADMIN))
        ok(await api("PATCH", f"/cis/{app}", body={"lifecycle": "maintenance"}, headers=ADMIN))
        ok(await api("PATCH", f"/cis/{app}", body={"organization_id": e.health}, headers=ADMIN))
        assert (await api("DELETE", f"/cis/{app}", headers=ADMIN)).status in (200, 204)
        ok(await api("POST", f"/cis/{app}/restore", headers=ADMIN))

    run(Settings(database_url=database), scenario)
    done = collect(database)
    assert done["changes"] == done["kept"] == 6, done
    found = events_after(database, start)
    assert kinds(found) == [
        ("ci.created", e.retail),
        ("ci.updated", e.retail),
        ("ci.lifecycle_changed", e.retail),
        ("ci.moved", e.health),
        ("ci.moved_out", e.retail),
        ("ci.deleted", e.health),
        ("ci.restored", e.health),
    ]
    by_type = {str(x["type"]): x for x in found}
    assert by_type["ci.created"]["subject_name"] == "ev-app"
    assert by_type["ci.created"]["class_code"] == "application"
    assert by_type["ci.updated"]["changed"] == ["criticality", "name"]
    assert by_type["ci.lifecycle_changed"]["data"] == {"from": "active", "to": "maintenance"}
    # The old organization gets the name it knew and nothing else.
    assert by_type["ci.moved_out"]["subject_name"] == "ev-app-2"
    assert by_type["ci.moved_out"]["changed"] == [] and by_type["ci.moved_out"]["data"] == {}
    for x in found:
        assert x["ci_id"] == made["app"] and x["actor"] == "olga" and x["origin"] == "api", x
    assert len({x["change_set_id"] for x in found}) == 6
    assert done["by_type"] == {"ci.created": 1, "ci.updated": 1, "ci.lifecycle_changed": 1, "ci.moved": 1,
                               "ci.moved_out": 1, "ci.deleted": 1, "ci.restored": 1}  # fmt: skip
    # Collected once: a second pass finds nothing.
    assert collect(database) == {"changes": 0, "kept": 0, "events": 0, "by_type": {}}


def test_relationships_and_collab_rows_give_events_in_the_organization_of_their_item(database: str) -> None:
    e = estate(database)
    start = last_event(database)
    made: dict[str, str] = {}

    async def scenario(api: Api) -> None:
        body = {"rel_type": "depends_on", "source_id": e.zeta_app, "target_id": e.alpha_app}
        made["rel"] = str(ok(await api("POST", "/relationships", body=body, headers=ADMIN), 201)["id"])
        assert (await api("DELETE", f"/relationships/{made['rel']}", headers=ADMIN)).status in (200, 204)
        # Across two units: the event gives no id of the other end.
        body = {"rel_type": "depends_on", "source_id": e.alpha_app2, "target_id": e.alpha_app}
        made["inside"] = str(ok(await api("POST", "/relationships", body=body, headers=ADMIN), 201)["id"])
        ok(await api("POST", f"/cis/{e.alpha_app}/notes", body={"body": "a note"}, headers=ADMIN), 201)
        link = {"label": "Runbook", "url": "https://wiki.example/runbook"}
        made["link"] = str(ok(await api("POST", f"/cis/{e.alpha_app}/links", body=link, headers=ADMIN), 201)["id"])
        tool = {"code": "jira", "name": "Jira", "url_template": "https://jira.example/browse/{ref}"}
        ok(await api("POST", "/ticket-systems", body=tool, headers=ADMIN), 201)
        ticket = {"system": "jira", "ref": "OPS-12"}
        made["ticket"] = str(ok(await api("POST", f"/cis/{e.zeta_app}/tickets", body=ticket, headers=ADMIN), 201)["id"])

    run(Settings(database_url=database), scenario)
    data = b"hello"
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga', 'a file', null, null, 'ui')")
        row = conn.execute(
            b"select collab.add_attachment(%s, 'notes.txt', 'text/plain', 'not_scanned', %s, %s)",
            (e.alpha_app, hashlib.sha256(data).hexdigest(), data),
        ).fetchone()
    assert row is not None
    attachment = str(as_dict(row[0])["id"])
    collect(database)
    found = events_after(database, start)
    assert kinds(found) == [
        ("rel.created", e.health),
        ("rel.deleted", e.health),
        ("rel.created", e.retail),
        ("note.added", e.retail),
        ("link.added", e.retail),
        ("ticket.linked", e.health),
        ("attachment.added", e.retail),
    ]
    rel = found[0]
    assert rel["ci_id"] == e.zeta_app and rel["subject_name"] == "zeta-app" and rel["class_code"] == "application"
    assert rel["data"] == {"rel_type": "depends_on", "other_organization": True}
    assert found[1]["data"] == rel["data"]
    assert found[2]["ci_id"] == e.alpha_app2
    assert found[2]["data"] == {
        "relationship_id": made["inside"],
        "rel_type": "depends_on",
        "target_ci_id": e.alpha_app,
    }
    assert found[3]["ci_id"] == e.alpha_app and set(as_dict(found[3]["data"])) == {"note_id"}
    assert found[4]["data"] == {"link_id": made["link"]}
    assert found[5]["data"] == {"ticket_id": made["ticket"], "system": "jira", "ref": "OPS-12"}
    assert found[6]["data"] == {"attachment_id": attachment} and found[6]["origin"] == "ui"
    assert "notes.txt" not in json.dumps(found)  # never the file name
    # The ticket tool itself, without an item, gives no event.
    assert all(x["ci_id"] is not None for x in found)


def test_two_change_sets_that_commit_in_the_other_order_are_both_collected(database: str) -> None:
    e = estate(database)
    start = last_event(database)
    insert = (
        b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', "
        b"%s from cmdb.ci_class k where k.code = 'application'"
    )
    with psycopg.connect(database) as first, psycopg.connect(database) as second:
        first.execute(b"select cmdb.begin_change('first', 'begins first, commits last')")
        first.execute(insert, ("ev-first", e.retail))
        second.execute(b"select cmdb.begin_change('second', 'begins second, commits first')")
        second.execute(insert, ("ev-second", e.health))
        second.commit()
        assert collect(database)["changes"] == 1  # the first one is not committed: not visible yet
        first.commit()
    assert collect(database)["changes"] == 1
    found = events_after(database, start)
    assert [(x["type"], x["subject_name"]) for x in found] == [("ci.created", "ev-second"), ("ci.created", "ev-first")]
    # The id of the later event is larger, its change set smaller: the id gives the order of collection.
    assert int(str(found[0]["change_set_id"])) > int(str(found[1]["change_set_id"]))
    assert pending(database) == 0


def test_two_collectors_at_once_make_no_double(database: str) -> None:
    e = estate(database)
    start = last_event(database)
    with psycopg.connect(database) as conn:
        for i in range(5):
            conn.execute(b"select cmdb.begin_change('olga', 'one item')")
            conn.execute(
                b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', "
                b"%s from cmdb.ci_class k where k.code = 'application'",
                (f"ev-two-{i}", e.retail),
            )
            conn.commit()
    with psycopg.connect(database) as one, psycopg.connect(database) as other:
        taken_one = as_dict(one.execute(b"select notify.collect(3)").fetchone()[0])  # type: ignore[index]
        # The first collector holds 3 change sets until it commits: the second one skips them.
        taken_other = as_dict(other.execute(b"select notify.collect(100)").fetchone()[0])  # type: ignore[index]
        other.commit()
        one.commit()
    assert (taken_one["changes"], taken_other["changes"]) == (3, 2)
    assert collect(database)["changes"] == 0
    found = events_after(database, start)
    assert sorted(str(x["subject_name"]) for x in found) == [f"ev-two-{i}" for i in range(5)]
    assert len({x["change_set_id"] for x in found}) == 5


def test_a_sync_change_makes_no_event_by_default_and_its_flag_is_cleared(database: str) -> None:
    e = estate(database)
    start = last_event(database)
    statement = (
        b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', "
        b"%s from cmdb.ci_class k where k.code = 'application'"
    )
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('tanium', 'a sync run', null, null, 'sync')")
        conn.execute(statement, ("ev-synced", e.retail))
        conn.commit()
    assert collect(database) == {"changes": 1, "kept": 0, "events": 0, "by_type": {}}
    assert pending(database) == 0 and events_after(database, start) == []
    # The setting decides: with `sync` in it, a sync change gives its events.
    with psycopg.connect(database) as conn:
        conn.execute(
            b'update notify.setting set value = \'["ui", "api", "csv", "job", "sync"]\' where key = \'collect_origins\''
        )
        conn.execute(b"select cmdb.begin_change('tanium', 'a sync run', null, null, 'sync')")
        conn.execute(statement, ("ev-synced-2", e.retail))
    assert collect(database)["events"] == 1
    assert [x["origin"] for x in events_after(database, start)] == ["sync"]


def test_the_list_of_events_filters_and_pages(database: str) -> None:
    e = estate(database)
    start = last_event(database)

    async def write(api: Api) -> None:
        for i in range(3):
            body = {"class": "application", "name": f"ev-list-{i}", "organization_id": e.retail, "lifecycle": "active"}
            ci = str(ok(await api("POST", "/cis", body=body, headers=ADMIN), 201)["id"])
            ok(await api("PATCH", f"/cis/{ci}", body={"lifecycle": "retired"}, headers=ADMIN))

    run(Settings(database_url=database), write)
    collect(database)
    ids = [int(str(x["id"])) for x in events_after(database, start)]
    assert len(ids) >= 6

    async def read(api: Api) -> None:
        page = ok(await api("GET", "/events?limit=2"))
        assert page["limit"] == 2 and page["offset"] == 0 and page["more"] is True
        items = [as_dict(x) for x in page["items"]]  # type: ignore[attr-defined]
        assert [x["id"] for x in items] == sorted(ids, reverse=True)[:2]
        top = items[0]
        assert set(top) >= {"id", "type", "at", "collected_at", "organization", "item", "changed", "origin",
                            "actor", "change_set_id", "data"}  # fmt: skip
        assert top["organization"] == {"id": e.retail, "name": "Alpha Retail"}
        assert as_dict(top["item"])["name"] == "ev-list-2" and as_dict(top["item"])["class"] == "application"
        assert top["type"] == "ci.lifecycle_changed" and top["data"] == {"from": "active", "to": "retired"}
        older = ok(await api("GET", "/events?limit=2&offset=2"))
        assert [as_dict(x)["id"] for x in older["items"]] == sorted(ids, reverse=True)[2:4]  # type: ignore[attr-defined]
        changed = ok(await api("GET", "/events?type=ci.lifecycle_changed&type=ci.restored&limit=200"))
        assert {as_dict(x)["type"] for x in changed["items"]} == {"ci.lifecycle_changed"}  # type: ignore[attr-defined]
        assert len(changed["items"]) == 3  # type: ignore[arg-type]
        of_health = ok(await api("GET", f"/events?organization={e.health}&limit=200"))
        assert all(as_dict(as_dict(x)["organization"])["id"] == e.health for x in of_health["items"])  # type: ignore[attr-defined]
        one = ok(await api("GET", f"/events?ci_id={as_dict(top['item'])['id']}"))
        assert [as_dict(x)["type"] for x in one["items"]] == ["ci.lifecycle_changed", "ci.created"]  # type: ignore[attr-defined]
        assert one["more"] is False
        assert (await api("GET", "/events?type=nothing")).status == 422
        assert (await api("GET", "/events?limit=201")).status == 422

    run(Settings(database_url=database), read)


def test_the_pump_and_the_cleanup_run_as_jobs_and_are_scheduled(database: str) -> None:
    import cairn.notify.jobs  # noqa: F401  (registers the job kinds)

    assert {"notify.pump", "notify.cleanup"} <= set(REGISTRY.kinds())
    assert "cairn.notify.jobs" in worker.HANDLER_MODULES
    e = estate(database)
    start = last_event(database)
    with psycopg.connect(database) as conn:
        schedules = conn.execute(
            b"select name, kind, cron from jobs.job_schedule where name like 'notify%%' order by name"
        ).fetchall()
        assert schedules == [("notify_cleanup", "notify.cleanup", "30 3 * * *"), ("notify_pump", "notify.pump",
                                                                                   "* * * * *")]  # fmt: skip
        for i in range(3):
            conn.execute(b"select cmdb.begin_change('olga', 'items for the pump')")
            conn.execute(
                b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', %s "
                b"from cmdb.ci_class k where k.code = 'application'",
                (f"ev-pump-{i}", e.retail),
            )
            conn.commit()
    registry = Registry()
    for kind in ("notify.pump", "notify.cleanup"):
        handler = REGISTRY.get(kind)
        assert handler is not None
        registry.register(kind)(handler)
    # Batches of 2: the run makes a second pass because the first one was full, then stops (no wait).
    pump = enqueue(database, "notify.pump", payload=psycopg.types.json.Jsonb({"batch": 2}))

    async def run_pump(w: worker.Worker) -> bool:
        return await w.run_once()

    assert with_worker(database, run_pump, registry)
    row = job_row(database, pump)
    # The pump also sends the webhook deliveries (migration 0083): none here.
    assert row["state"] == "done" and row["result"] == {
        "passes": 2, "changes": 3, "events": 3, "sent": 0, "retry": 0, "failed": 0}, row  # fmt: skip
    assert len(events_after(database, start)) == 3
    bad = enqueue(database, "notify.pump", payload=psycopg.types.json.Jsonb({"batch": 0}), max_attempts=1)
    assert with_worker(database, run_pump, registry)
    assert "`batch` must be a whole number" in str(job_row(database, bad)["error"])

    # The clean-up deletes the events older than `event_days` (30) only.
    with psycopg.connect(database) as conn:
        conn.execute(b"update notify.event set at = now() - interval '31 days' where id = %s", (start + 1,))
    cleanup = enqueue(database, "notify.cleanup")
    assert with_worker(database, run_pump, registry)
    assert job_row(database, cleanup)["result"] == {"deleted": 1, "deliveries_deleted": 0}  # deliveries: 0083
    assert len(events_after(database, start)) == 2


def test_openapi_describes_the_events_endpoint() -> None:
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    get = doc["paths"]["/events"]["get"]
    assert get["operationId"] == "list_events" and get["tags"] == ["notify"]
    assert [p["in"] for p in get["parameters"]] == ["query"] * 5
    assert set(doc["components"]["schemas"]["NotifyEvent"]["properties"]["type"]["enum"]) >= {
        "ci.created",
        "ticket.linked",
    }


def test_a_hard_delete_of_a_deleted_item_gives_no_second_deleted_event(database: str) -> None:
    e = estate(database)
    start = last_event(database)
    insert = (
        b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', "
        b"%s from cmdb.ci_class k where k.code = 'application' returning id"
    )
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga', 'two items', null, null, 'api')")
        row = conn.execute(insert, ("ev-soft-then-hard", e.retail)).fetchone()
        live = conn.execute(insert, ("ev-hard-only", e.retail)).fetchone()
    assert row is not None and live is not None
    gone, kept = str(row[0]), str(live[0])
    steps: list[tuple[bytes, str]] = [
        (b"update cmdb.ci set deleted_at = now() where id = %s", gone),  # soft delete: ci.deleted
        (b"delete from cmdb.ci where id = %s", gone),  # hard delete of a deleted item: no second ci.deleted
        (b"delete from cmdb.ci where id = %s", kept),  # hard delete of a live item: ci.deleted
    ]
    for statement, ci in steps:
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('olga', 'delete', null, null, 'api')")
            conn.execute(statement, (ci,))
    done = collect(database)
    assert done["changes"] == done["kept"] == 4, done
    found = [(x["type"], x["ci_id"]) for x in events_after(database, start)]
    assert found == [("ci.created", gone), ("ci.created", kept), ("ci.deleted", gone), ("ci.deleted", kept)], found


SETTING_VALUES = [
    ("event_days", "7", True),
    ("event_days", "3650", True),
    ("event_days", "7.5", False),  # notify.cleanup reads it as an int: the daily job would fail
    ("event_days", "7.0", False),
    ("event_days", "0", False),
    ("event_days", '"7"', False),
    ("collect_origins", '["ui", "sync"]', True),
    ("collect_origins", "[]", True),
    ("collect_origins", '["ui", "webhook"]', False),  # not an origin of a change set
    ("collect_origins", '["UI"]', False),
    ("collect_origins", "[1]", False),
    ("collect_origins", '[["ui"]]', False),
    ("collect_origins", '"ui"', False),
]


def test_the_settings_take_only_values_the_jobs_can_use(database: str) -> None:
    """event_days is a whole number (notify.cleanup casts it to int); collect_origins holds only origins of
    cmdb.change_set (migration 0010)."""
    statement = b"update notify.setting set value = %s::jsonb where key = %s"
    with psycopg.connect(database, autocommit=True) as conn:
        for key, value, accepted in SETTING_VALUES:
            if accepted:
                with conn.transaction(force_rollback=True):
                    assert conn.execute(statement, (value, key)).rowcount == 1, (key, value)
                    assert conn.execute(b"select notify.cleanup()").fetchone() == ({"deleted": 0},)
                    assert conn.execute(b"select notify.collect(10)").fetchone() is not None
            else:
                try:
                    with conn.transaction(force_rollback=True):
                        conn.execute(statement, (value, key))
                except psycopg.errors.CheckViolation:
                    continue
                pytest.fail(f"the setting {key} took {value}")
