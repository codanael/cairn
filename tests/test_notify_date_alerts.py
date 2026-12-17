"""Phase 7, step 10: alerts before a date (roadmap 7.3, part 4; migration 0088; ADR 0076).

- An item whose date is 25 days away fires the 30-day threshold of {90, 30, 7} once (one line, not two), and not again
  the next night; at 7 days the 7-day threshold fires. After a change of the date the alert can fire again. A night
  that was missed is caught up ("at most N days left"). A past date never fires.
- Recipients who may not read the organization of the item get nothing; one night of an alert gives one line per
  person (and organization), with item_count.
- The preview counts the items that would fire tonight and writes nothing; a saved alert leaves out what it fired.
- A scope that no longer fits the model makes the alert "Needs a fix": the job skips it and the other alerts go on.
- The job runs one statement per alert (counted on the statements it names), with the night of the clock it is given.
- `cairn.notify.api.emit` inserts pending events that the next pass matches with the triggers.
- The two seeded alerts are off; the API is for administrators only, and refuses a date field that is not a date.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import logging
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, timedelta

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg_pool import AsyncConnectionPool

import cairn.notify.jobs  # registers the job kinds
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.jobs.api import REGISTRY, JobContext
from cairn.notify.api import NewEvent, emit
from cairn.telemetry import Telemetry
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "date alert test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("notify-date-alerts-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "notify_date_alerts")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def sql(url: str, query: bytes, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(query, params).fetchall()


def collect(url: str) -> dict[str, object]:
    return as_dict(sql(url, b"select notify.collect(100000)")[0][0])


def estate(url: str, *, isolated: bool) -> Estate:
    e = build(url, isolated=isolated)
    collect(url)
    return e


def api(url: str, method: str, path: str, body: object = None) -> Answer:
    async def scenario(a: Api) -> Answer:
        return await a(method, path, body=body, headers=ADMIN)

    return run(Settings(database_url=url), scenario)


def licence(url: str, name: str, org: str, end: date | None) -> str:
    body: dict[str, object] = {"class": "software_licence", "name": name, "organization_id": org, "lifecycle": "active"}
    if end is not None:
        body["attrs"] = {"licence_end": end.isoformat()}
    return str(ok(api(url, "POST", "/cis", body), 201)["id"])


def add_alert(url: str, code: str, recipients: dict[str, object], **fields: object) -> dict[str, object]:
    body: dict[str, object] = {"code": code, "name": f"Alert {code}", "class_code": "software_licence",
                               "date_field": "attr:licence_end", "days_before": [90, 30, 7],
                               "recipients": recipients, **fields}  # fmt: skip
    return ok(api(url, "POST", "/date-alerts", body), 201)


def night(url: str, day: date) -> list[dict[str, object]]:
    """One night of the job (each alert that is on, one statement each), then one pass of the pump."""
    rows = sql(
        url,
        b"select notify.date_alert_run(a.id, %s) from notify.date_alert a where a.enabled order by a.code",
        day,
    )
    done = [as_dict(r[0]) for r in rows]
    collect(url)
    return done


def lines(url: str, person: str) -> list[dict[str, object]]:
    rows = sql(
        url,
        b"select jsonb_build_object('org_id', n.org_id, 'ci_id', n.ci_id, 'item_count', n.item_count, "
        b"'params', n.params) from notify.notification n where n.person_id = %s and n.kind = 'date_alert' order by n.id",
        person,
    )
    return [as_dict(r[0]) for r in rows]


def sent(url: str, code: str) -> list[tuple[object, ...]]:
    return sql(
        url,
        b"select s.ci_id::text, s.date_value, s.days from notify.date_alert_sent s "
        b"join notify.date_alert a on a.id = s.alert_id where a.code = %s order by s.ci_id, s.date_value, s.days",
        code,
    )


def today() -> date:
    return datetime.now(UTC).date()


# --- Which threshold fires --------------------------------------------------------------------------------------------


def test_twenty_five_days_left_fires_the_30_day_threshold_once(database: str) -> None:
    e = estate(database, isolated=True)
    d0 = today()
    lic = licence(database, "lic-25", e.retail, d0 + timedelta(days=25))
    add_alert(database, "lic", {"people": [e.alma]})
    done = night(database, d0)
    assert done == [{"alert": "lic", "needs_fix": False, "items": 1, "cleared": 0}], done
    assert sent(database, "lic") == [(lic, d0 + timedelta(days=25), 30)]  # 30 only: 90 was passed already
    found = lines(database, e.alma)
    assert len(found) == 1, found
    params = as_dict(found[0]["params"])
    assert found[0]["ci_id"] == lic and found[0]["item_count"] == 1 and found[0]["org_id"] == e.retail
    assert params["alert"] == "lic" and params["days"] == [30] and params["days_left"] == 25
    assert params["date"] == (d0 + timedelta(days=25)).isoformat() and params["night"] == d0.isoformat()
    assert params["field_label"] == "End" and as_dict(params["item"])["name"] == "lic-25"
    # The next nights: 24 days left, nothing; and 90 never fires for this date.
    for n in range(1, 5):
        assert night(database, d0 + timedelta(days=n))[0]["items"] == 0
    assert len(lines(database, e.alma)) == 1
    # 7 days left: the 7-day threshold.
    assert night(database, d0 + timedelta(days=18))[0]["items"] == 1
    assert [x[2] for x in sent(database, "lic")] == [7, 30]
    assert len(lines(database, e.alma)) == 2


def test_a_missed_night_is_caught_up_and_a_past_date_never_fires(database: str) -> None:
    e = estate(database, isolated=True)
    d0 = today()
    lic = licence(database, "lic-31", e.retail, d0 + timedelta(days=31))
    licence(database, "lic-past", e.retail, d0 - timedelta(days=1))
    licence(database, "lic-none", e.retail, None)
    add_alert(database, "lic", {"people": [e.alma]})
    assert night(database, d0)[0]["items"] == 1  # 31 days: the 90-day threshold
    # The night with 30 days left is missed; the next one (29 left) still fires 30.
    assert night(database, d0 + timedelta(days=2))[0]["items"] == 1
    assert sent(database, "lic") == [(lic, d0 + timedelta(days=31), 30), (lic, d0 + timedelta(days=31), 90)]
    # On the day itself and later: a threshold of 0 fires on the day; a passed date clears its rows and never fires.
    ok(api(database, "PATCH", "/date-alerts/lic", {"days_before": [90, 30, 7, 0]}))
    assert night(database, d0 + timedelta(days=31))[0]["items"] == 1
    done = night(database, d0 + timedelta(days=32))[0]
    assert done["items"] == 0 and done["cleared"] == 3, done
    assert sent(database, "lic") == []


def test_after_a_change_of_the_date_the_alert_can_fire_again(database: str) -> None:
    e = estate(database, isolated=True)
    d0 = today()
    lic = licence(database, "lic-move", e.retail, d0 + timedelta(days=20))
    add_alert(database, "lic", {"people": [e.alma]})
    assert night(database, d0)[0]["items"] == 1
    assert night(database, d0 + timedelta(days=1))[0]["items"] == 0
    # The licence is renewed for 10 more days: a new date, so the 30-day threshold fires again for it.
    ok(api(database, "PATCH", f"/cis/{lic}", {"attrs": {"licence_end": (d0 + timedelta(days=30)).isoformat()}}))
    assert night(database, d0 + timedelta(days=2))[0]["items"] == 1
    assert {x[1] for x in sent(database, "lic")} == {d0 + timedelta(days=20), d0 + timedelta(days=30)}
    assert len(lines(database, e.alma)) == 2


# --- Who gets a line --------------------------------------------------------------------------------------------------


def test_recipients_outside_the_organization_get_nothing(database: str) -> None:
    e = estate(database, isolated=True)
    d0 = today()
    lic = licence(database, "lic-owner", e.retail, d0 + timedelta(days=5))
    ok(api(database, "POST", f"/cis/{lic}/contacts", {"party_id": e.alma, "role": "owner"}), 201)
    ok(api(database, "POST", f"/cis/{lic}/contacts", {"party_id": e.zelda, "role": "owner"}), 201)
    # Zelda reads Zeta Health only: as a person and as an owner of the item, she gets nothing.
    add_alert(database, "lic", {"people": [e.zelda], "contact_roles": ["owner"]})
    collect(database)
    night(database, d0)
    assert len(lines(database, e.alma)) == 1
    assert lines(database, e.zelda) == []


def test_an_alert_scoped_to_an_organization_reads_only_its_subtree(database: str) -> None:
    e = estate(database, isolated=False)
    d0 = today()
    licence(database, "lic-retail", e.retail, d0 + timedelta(days=5))
    licence(database, "lic-health", e.health, d0 + timedelta(days=5))
    add_alert(database, "lic", {"people": [e.olga]}, organization_id=e.health)
    assert night(database, d0)[0]["items"] == 1
    assert [x["org_id"] for x in lines(database, e.olga)] == [e.health]


def test_one_night_of_an_alert_gives_one_line_per_person(database: str, key: TestKey) -> None:
    e = estate(database, isolated=True)
    d0 = today()
    for n, days in enumerate((3, 25, 60, 61, 200)):
        licence(database, f"lic-many-{n}", e.retail, d0 + timedelta(days=days))
    add_alert(database, "lic", {"teams": [e.alpha_team]})
    assert night(database, d0)[0]["items"] == 4  # 200 days: beyond 90
    found = lines(database, e.alma)
    assert len(found) == 1 and found[0]["item_count"] == 4 and found[0]["ci_id"] is None, found
    params = as_dict(found[0]["params"])
    assert params["days"] == [90, 30, 7] and "item" not in params and "date" not in params
    # The same night met again by a second pass (the events taken in two parts): the line grows, no second line.
    licence(database, "lic-many-late", e.retail, d0 + timedelta(days=4))
    assert night(database, d0)[0]["items"] == 1
    found = lines(database, e.alma)
    assert len(found) == 1 and found[0]["item_count"] == 5, found
    # The person reads it in the bell, with the sentence's names and codes.
    who = token(key, "alma", "rssi")

    async def scenario(a: Api) -> None:
        page = ok(await a("GET", "/notifications", token=who))
        item = as_dict(page["items"][0])  # type: ignore[index]
        assert item["kind"] == "date_alert" and item["item_count"] == 5
        assert as_dict(item["params"])["alert_name"] == "Alert lic"

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_lines_of_an_alert_follow_the_email_setting_of_alerts(database: str) -> None:
    e = estate(database, isolated=True)
    d0 = today()
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga', 'an address for the mail')")
        conn.execute(b"update party.party set email = 'alma@example.test' where id = %s", (e.alma,))
    licence(database, "lic-mail", e.retail, d0 + timedelta(days=5))
    add_alert(database, "lic", {"people": [e.alma]})
    sql(database, b"select notify.date_alert_run(a.id, %s) from notify.date_alert a where a.code = 'lic'", d0)
    done = as_dict(sql(database, b"select notify.collect(100, true)")[0][0])
    assert done["emitted"] == 1 and done["date_alerts"] == 1 and done["emails"] == 1, done


# --- The preview, a broken scope, the job -----------------------------------------------------------------------------


def test_the_preview_counts_without_writing(database: str) -> None:
    e = estate(database, isolated=True)
    d0 = datetime.now(UTC).date()
    for n, days in enumerate((3, 25, 26, 60)):
        licence(database, f"lic-pre-{n}", e.retail, d0 + timedelta(days=days))
    body: dict[str, object] = {"class_code": "software_licence", "date_field": "attr:licence_end",
                               "days_before": [90, 30, 7]}  # fmt: skip
    before = sql(database, b"select (select count(*) from notify.event), (select count(*) from notify.date_alert_sent)")
    preview = ok(api(database, "POST", "/date-alerts/preview", body))
    assert preview["items"] == 4, preview
    assert preview["thresholds"] == [{"days": 90, "items": 1}, {"days": 30, "items": 2}, {"days": 7, "items": 1}]
    assert sql(database, b"select (select count(*) from notify.event), (select count(*) from notify.date_alert_sent)") \
        == before  # fmt: skip
    # A saved alert: what it fired tonight is left out of its preview.
    add_alert(database, "lic", {"people": [e.alma]})
    night(database, d0)
    again = ok(api(database, "POST", "/date-alerts/preview", {**body, "code": "lic"}))
    assert again["items"] == 0, again
    assert ok(api(database, "POST", "/date-alerts/preview", body))["items"] == 4
    # A date field that is not a date: 422 with words.
    bad = api(database, "POST", "/date-alerts/preview", {**body, "date_field": "attr:publisher"})
    assert bad.status == 422 and "not a date" in str(bad.body), bad.body


def test_a_broken_scope_needs_a_fix_and_is_skipped(database: str) -> None:
    e = estate(database, isolated=True)
    d0 = today()
    licence(database, "lic-broken", e.retail, d0 + timedelta(days=5))
    add_alert(database, "a-broken", {"people": [e.alma]})
    add_alert(database, "b-fine", {"people": [e.alma]})
    # The model moves on under the alert (as when an attribute is removed): its condition names a field that is gone.
    with psycopg.connect(database) as conn:
        conn.execute(b"alter table notify.date_alert disable trigger date_alert_0_rules")
        conn.execute(
            b"update notify.date_alert set scope = scope || "
            b"'{\"where\": {\"field\": \"attr:gone_attr\", \"op\": \"is_set\"}}' where code = 'a-broken'"
        )
        conn.execute(b"alter table notify.date_alert enable trigger date_alert_0_rules")
    done = night(database, d0)
    assert done[0]["alert"] == "a-broken" and done[0]["needs_fix"] is True and done[0]["items"] == 0
    assert done[1]["alert"] == "b-fine" and done[1]["items"] == 1
    broken = ok(api(database, "GET", "/date-alerts/a-broken"))
    assert broken["state"] == "needs_fix" and "gone_attr" in str(broken["problem"]), broken
    # Fixed by an administrator: ok again, and it runs.
    ok(api(database, "PATCH", "/date-alerts/a-broken", {"condition": None}))
    assert ok(api(database, "GET", "/date-alerts/a-broken"))["state"] == "ok"
    assert night(database, d0)[0]["items"] == 1


class _CountingDb(jobs_store.Db):
    """Counts the statements a handler runs, by name."""

    def __init__(self, pool: AsyncConnectionPool, telemetry: Telemetry) -> None:
        super().__init__(pool, telemetry)
        self.names: list[str] = []

    async def run(
        self,
        conn: psycopg.AsyncConnection,
        name: str,
        sql: str,
        params: Mapping[str, object] | None = None,
        *,
        quiet: bool = False,
    ) -> object | None:
        self.names.append(name)
        return await super().run(conn, name, sql, params, quiet=quiet)


def _job[T](url: str, go: object) -> tuple[_CountingDb, T]:
    async def main() -> tuple[_CountingDb, T]:
        telemetry = Telemetry.create(Settings(database_url=url))
        try:
            async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
                db = _CountingDb(pool, telemetry)
                ctx = JobContext(1, "notify.date_alerts", 1, logging.getLogger("test"), db)
                return db, await go(ctx)  # type: ignore[operator]
        finally:
            telemetry.shutdown()

    return asyncio.run(main())


def test_the_job_runs_one_statement_per_alert_for_the_night_of_its_clock(database: str) -> None:
    e = estate(database, isolated=True)
    d0 = today()
    licence(database, "lic-job", e.retail, d0 + timedelta(days=40))
    for code in ("job-a", "job-b", "job-c"):
        add_alert(database, code, {"people": [e.alma]})
    assert "notify.date_alerts" in REGISTRY.kinds()
    assert sql(database, b"select kind, cron from jobs.job_schedule where name = 'date_alerts'") == [
        ("notify.date_alerts", "15 2 * * *")
    ]
    clock = datetime.combine(d0 + timedelta(days=12), datetime.min.time(), UTC)  # 28 days left: 30

    db, result = _job(database, lambda ctx: cairn.notify.jobs.run_date_alerts(ctx, lambda: clock))
    assert result == {"day": (d0 + timedelta(days=12)).isoformat(), "alerts": 3, "needs_fix": 0}
    # The list of alerts, then per alert its time limit and one statement. Nothing per item.
    assert db.names.count("date alert run") == 3
    assert len(db.names) == 1 + 2 * 3, db.names
    assert {x[2] for x in sent(database, "job-b")} == {30}


def test_emit_inserts_pending_events_that_the_next_pass_matches(database: str) -> None:
    e = estate(database, isolated=True)
    trigger = {"code": "dates", "name": "Dates", "event_types": ["date.approaching"], "action": "notify",
               "recipients": {"people": [e.alma]}, "origins": ["job"]}  # fmt: skip
    ok(api(database, "POST", "/triggers", trigger), 201)
    event = NewEvent(type="date.approaching", org_id=e.retail, actor="a-test-job", ci_id=e.alpha_app,
                     subject_name="alpha-app", data={"note": "from another module"})  # fmt: skip

    _db, made = _job(database, lambda ctx: emit(ctx, [event]))
    assert made == 1
    assert sql(database, b"select origin, change_set_id, pending from notify.event where actor = 'a-test-job'") == [
        ("job", None, True)
    ]
    done = collect(database)
    assert done["emitted"] == 1 and done["notifications"] == 1 and done["date_alerts"] == 0, done
    assert sql(database, b"select pending from notify.event where actor = 'a-test-job'") == [(False,)]
    assert "emitted" not in collect(database)  # taken once


# --- The API ------------------------------------------------------------------------------------------------------------


def test_the_seeded_alerts_are_off_and_the_api_is_for_administrators(database: str, key: TestKey) -> None:
    e = estate(database, isolated=True)
    listed = ok(api(database, "GET", "/date-alerts"))
    seeded = {as_dict(x)["code"]: as_dict(x) for x in listed["items"]}  # type: ignore[union-attr]
    assert {"end-of-support", "licence-end"} <= set(seeded)
    eos, lic = seeded["end-of-support"], seeded["licence-end"]
    assert eos["enabled"] is False and eos["date_field"] == "end_of_support" and eos["days_before"] == [90, 30, 7]
    assert eos["name"] == "End of support in 90, 30 and 7 days, to the owner" and eos["class_code"] is None
    assert lic["enabled"] is False and lic["class_code"] == "software_licence"
    assert lic["date_field"] == "attr:licence_end" and lic["date_field_label"] == "End"
    owner = [r["code"] for r in as_dict(eos["recipients"])["contact_roles"]]  # type: ignore[index,union-attr]
    assert owner == ["owner"]
    made = add_alert(database, "new-one", {"people": [e.alma]}, days_before=[7, 30, 30, 90])
    assert made["days_before"] == [90, 30, 7] and made["state"] == "ok" and made["sent"] == 0
    assert api(database, "POST", "/date-alerts", {**made, "code": "x"}).status == 422  # extra fields
    bad = api(database, "POST", "/date-alerts", {"code": "bad", "name": "Bad", "date_field": "attr:publisher",
                                                 "days_before": [7], "recipients": {"people": [e.alma]}})  # fmt: skip
    assert bad.status == 422 and "not a date" in str(bad.body), bad.body
    dup = api(database, "POST", "/date-alerts", {"code": "new-one", "name": "Again", "date_field": "end_of_support",
                                                 "days_before": [7], "recipients": {"people": [e.alma]}})  # fmt: skip
    assert dup.status == 409
    stale = api(database, "PATCH", "/date-alerts/new-one", {"enabled": False, "row_version": 9})
    assert stale.status == 409
    history = sql(database, b"select op from notify.history where kind = 'date_alert' and code = 'new-one'")
    assert history == [("insert",)]
    assert api(database, "DELETE", "/date-alerts/new-one").status == 204
    assert api(database, "GET", "/date-alerts/new-one").status == 404
    reader = token(key, "alma", "rssi")

    async def scenario(a: Api) -> None:
        for method, path, body in (
            ("GET", "/date-alerts", None),
            ("GET", "/date-alerts/end-of-support", None),
            ("POST", "/date-alerts/preview", {"date_field": "end_of_support", "days_before": [7]}),
            ("DELETE", "/date-alerts/end-of-support", None),
        ):
            assert (await a(method, path, body=body, token=reader)).status == 403, path

    run(oidc(database), scenario, FakeIssuer([key]))
