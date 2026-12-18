"""Phase 7, step 4: the tenancy checks of tests/test_tenancy_rls.py for the schema `notify` (ADR 0017, ADR 0070).

- Every table of `notify` that cairn_scoped may read has row level security and a policy; no function of `notify`,
  nor the new functions of cmdb and collab, is SECURITY DEFINER; cairn_scoped without a scope sees no event.
- With read isolation on, a reader or a writer of unit B never sees an event of unit A, by any filter, and no answer
  names anything of unit A. An item that moved from unit B to unit A gives unit B `ci.moved_out` with its old name,
  never the new one; unit A gets `ci.moved` and never the old name. A relationship from unit A to unit B gives unit A
  an event without the ids of the other end. The leak suite of tests/test_tenancy_rls.py calls GET /events too.
- With read isolation off (the write check on), every unit reads every event, as it reads every item.
- The list of events stays cheap: its estimated cost is under `jit_above_cost`, as the owner and as a scoped caller,
  with 20,000 events of other units.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn.config import Settings
from cairn.notify import store
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_notify_triggers import listen_to_everything
from test_tenancy_rls import Estate, _new_database, assert_no_leak, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "notify tenancy test"}
# Words only unit A writes: none may reach unit B.
CANARY = "alphaevent"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("notify-tenancy-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    url = _new_database(postgres, "notify_rls")
    listen_to_everything(url)  # since migration 0084, an event is built only when an enabled trigger listens to it
    yield url


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def collect(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select notify.collect(100000)")


def _zara(url: str, e: Estate) -> None:
    """Zara (rssi, read-only) with a read grant on Zeta Health: a reader of unit B."""

    async def scenario(api: Api) -> None:
        zara = ok(
            await api(
                "POST",
                "/people",
                body={"name": "Zara Reader", "organization_id": e.health, "keycloak_subject": "sub-zara"},
                headers=ADMIN,
            ),
            201,
        )
        body = {"organization_id": e.health, "level": "read", "party_id": zara["id"]}
        ok(await api("POST", "/grants", body=body, headers=ADMIN), 201)

    run(Settings(database_url=url), scenario)


def _write_in_unit_a(url: str, e: Estate, key: TestKey) -> None:
    """Alma (writer of unit A) writes items, a note, a link and a relationship to unit B; then a pass collects."""
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        body = {"class": "application", "name": f"{CANARY}-app", "organization_id": e.retail, "lifecycle": "active"}
        ci = str(ok(await api("POST", "/cis", body=body, token=alma), 201)["id"])
        ok(await api("PATCH", f"/cis/{ci}", body={"lifecycle": "maintenance"}, token=alma))
        ok(await api("POST", f"/cis/{ci}/notes", body={"body": f"{CANARY} note"}, token=alma), 201)
        link = {"label": CANARY, "url": f"https://{CANARY}.example/"}
        ok(await api("POST", f"/cis/{ci}/links", body=link, token=alma), 201)
        assert (await api("DELETE", f"/cis/{ci}", token=alma)).status in (200, 204)

    run(oidc(url), scenario, FakeIssuer([key]))
    collect(url)


def _events(reply: Answer) -> list[dict[str, object]]:
    return [as_dict(x) for x in ok(reply)["items"]]  # type: ignore[attr-defined]


def test_a_reader_of_unit_b_never_sees_an_event_of_unit_a(database: str, key: TestKey) -> None:
    e = build(database)
    _zara(database, e)
    _write_in_unit_a(database, e, key)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    zara = token(key, "zara", "rssi")
    with psycopg.connect(database) as conn:
        row = conn.execute(b"select count(*) from notify.event where org_id = %s", (e.retail,)).fetchone()
    assert row is not None and int(str(row[0])) >= 8  # the estate and the writes of Alma

    async def scenario(api: Api) -> None:
        mine = _events(await api("GET", "/events?limit=200", token=alma))
        types = {(x["type"], as_dict(x["item"])["name"]) for x in mine if x["item"]}
        assert {("ci.created", f"{CANARY}-app"), ("note.added", f"{CANARY}-app"), ("ci.deleted", f"{CANARY}-app")} <= (
            types
        )
        # Unit A sees its moved item under its new name only, and the link to unit B without its ids.
        assert ("ci.moved", "alpha-moved") in types
        assert_no_leak(e, "GET /events as alma", await api("GET", "/events?limit=200", token=alma))
        cross = [x for x in mine if x["type"] == "rel.created" and as_dict(x["item"])["id"] == e.alpha_app2]
        assert cross and all(as_dict(x["data"]).get("other_organization") is True for x in cross)

        a_item = next(str(as_dict(x["item"])["id"]) for x in mine if x["type"] == "ci.created" and x["item"]
                      and as_dict(x["item"])["name"] == f"{CANARY}-app")  # fmt: skip
        for who in (zara, zelda):
            for query in (
                "limit=200",
                f"organization={e.retail}",
                f"ci_id={a_item}",
                f"ci_id={e.alpha_app}",
                "type=note.added&type=link.added",
                "type=ci.created&limit=200&offset=0",
            ):
                reply = await api("GET", f"/events?{query}", token=who)
                assert reply.status == 200, (query, reply.body)
                text = json.dumps(reply.body)
                assert CANARY not in text and e.retail not in text and "alpha" not in text, (query, text)
                orgs = {as_dict(x["organization"])["id"] for x in _events(reply)}
                assert orgs <= {e.health, e.it}, (query, orgs)
            # Unit B sees the item that left it under its old name, never the new one.
            theirs = _events(await api("GET", "/events?limit=200", token=who))
            assert ("ci.moved_out", "zeta-old-name") in {
                (x["type"], as_dict(x["item"])["name"]) for x in theirs if x["item"]
            }

    run(oidc(database), scenario, FakeIssuer([key]))


def test_with_read_isolation_off_every_unit_reads_every_event(database: str, key: TestKey) -> None:
    e = build(database, isolated=False)

    async def checks_on(api: Api) -> None:
        ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ADMIN))

    run(Settings(database_url=database), checks_on)
    _write_in_unit_a(database, e, key)
    zelda = token(key, "zelda", "product-owner")

    async def scenario(api: Api) -> None:
        seen = _events(await api("GET", f"/events?organization={e.retail}&limit=200", token=zelda))
        assert f"{CANARY}-app" in {as_dict(x["item"])["name"] for x in seen if x["item"]}

    run(oidc(database), scenario, FakeIssuer([key]))


def test_every_table_of_notify_has_row_level_security_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        tables = conn.execute(
            b"select c.relname, c.relrowsecurity, has_table_privilege('cairn_scoped', c.oid, 'select'), "
            b"exists (select 1 from pg_policy p where p.polrelid = c.oid) "
            b"from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'notify' and c.relkind in ('r', 'p')"
        ).fetchall()
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where (n.nspname = 'notify' or p.proname in ('take_pending_changes', 'events_of')) and p.prosecdef"
        ).fetchall()
        views = conn.execute(
            b"select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'notify' and c.relkind in ('v', 'm')"
        ).fetchall()
        # The collector's functions are not for requests: only the owner of the tables runs them.
        callable_by_scoped = conn.execute(
            b"select p.oid::regprocedure::text from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where p.proname in ('take_pending_changes', 'events_of', 'collect', 'cleanup') "
            b"and n.nspname in ('cmdb', 'collab', 'notify') "
            b"and has_function_privilege('cairn_scoped', p.oid, 'execute')"
        ).fetchall()
    found = {t[0]: t for t in tables}
    assert {"event", "setting"} <= set(found)
    assert all(t[1] for t in tables), tables  # row level security on every table
    readable = [t for t in tables if t[2]]
    # The tables of webhooks (migration 0083) are readable only through their policies for administrators; the
    # notifications (migration 0085) and the email settings (migration 0086) only through theirs, for their own person;
    # the alerts before a date (migration 0088) are readable by administrators only.
    assert {t[0] for t in readable} == {"event", "webhook", "trigger", "delivery", "history", "notification",
                                        "person_setting", "date_alert", "date_alert_sent"}, tables  # fmt: skip
    assert all(t[3] for t in readable), tables
    assert definers == []
    assert views == [], "a view of notify needs security_invoker = true: add it to this test"
    assert callable_by_scoped == []


def test_fail_closed_cairn_scoped_without_a_scope_sees_no_event(database: str) -> None:
    build(database)
    collect(database)
    with psycopg.connect(database) as conn:
        row = conn.execute(b"select count(*) from notify.event").fetchone()
        assert row is not None and int(str(row[0])) > 0
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from notify.event").fetchone() == (0,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(b"select notify.collect(10)")


def test_the_list_of_events_is_too_cheap_to_be_compiled(database: str) -> None:
    """docs/data-access.md rule 7: with 20,000 events of unit B, the list as a scoped caller of unit A and as the
    owner keeps an estimated cost under `jit_above_cost` (a compiled plan costs more time than the statement)."""
    e = build(database)
    collect(database)
    with psycopg.connect(database) as conn:
        conn.execute(
            b"insert into notify.event (type, at, org_id, ci_id, subject_name, actor) "
            b"select 'ci.updated', now(), %s, %s, 'zeta-app', 'zelda' from generate_series(1, 20000)",
            (e.health, e.zeta_app),
        )
        conn.commit()
        conn.execute(b"analyze notify.event")
        row = conn.execute(b"select current_setting('jit_above_cost')::float").fetchone()
        assert row is not None
        limit = float(str(row[0]))
        params: dict[str, object] = {"types": None, "org": None, "ci": None, "limit": 200, "offset": 0}
        for who in ("owner", "scoped"):
            for extra in ({}, {"types": ["note.added"]}, {"org": e.retail}):
                with conn.transaction():
                    if who == "scoped":
                        conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (f"{{{e.retail},{e.it}}}",))
                        conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                        conn.execute(b"set local role cairn_scoped")
                    query = {**params, **extra}
                    plan = conn.execute(b"explain (format json) " + store.EVENTS.encode(), query).fetchone()
                    assert plan is not None
                    cost = float(plan[0][0]["Plan"]["Total Cost"])
                    assert cost < limit, (who, extra, cost, limit)
                    answer = conn.execute(store.EVENTS.encode(), query).fetchone()
                    assert answer is not None
                    items = as_dict(answer[0])["items"]
                    if who == "scoped":
                        assert all(as_dict(x)["organization"]["id"] != e.health for x in items)  # type: ignore[attr-defined, index]
