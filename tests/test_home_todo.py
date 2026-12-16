"""UX plan step U15: the "To do" counts of Data care, `GET /home/todo`, and the filter "needs action" of Sync runs.

- `GET /home/todo` gives, in one statement as the caller, the runs that need a person (waiting for approval, held by
  the safety stop, failed and the newest of their source), the records to review, the records to link, the pairs of
  possible duplicates and the errors of the last data quality run (with the rules in error and the worst one).
- Each count equals the number of the page of today for the same caller: `GET /sync-runs?needs_action=true`,
  `GET /sync-review`, `GET /source-records?filter=to_link`, `GET /reports/duplicates` and `GET /quality/summary`.
- Tenancy: a unit counts only the runs and records of its own sources and the items it reads; sign-in off counts all.
- `GET /sync-runs?needs_action=true` keeps a failed run only while it is the newest run of its source.

The estate of tests/test_tenancy_rls.py: Alma writes Alpha Retail (unit A), Zelda writes Zeta Health (unit B). The runs,
records and the counts of the data quality run are written in SQL, as the jobs leave them.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import datetime
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo
from cairn.config import Settings
from cairn.reporting import store
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import ACTOR, ZETA_ACTOR, Estate, _new_database, assert_no_leak, build, token

# The tests share one estate and the last one adds a run: the file is one group, on one worker, in file order.
pytestmark = pytest.mark.xdist_group("home_todo")


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("home-todo-key-1")


@dataclass(frozen=True)
class Setup:
    url: str
    e: Estate


def _source(conn: psycopg.Connection[tuple[object, ...]], code: str, org: str) -> int:
    row = conn.execute(
        b"insert into recon.source (code, label, kind, org_id, roles) values (%s, %s, 'push', %s, '{importer}') "
        b"returning id",
        (code, code.upper(), org),
    ).fetchone()
    assert row is not None
    return int(str(row[0]))


def _run(conn: psycopg.Connection[tuple[object, ...]], source: int, state: str, stop: str | None = None) -> int:
    row = conn.execute(
        b"insert into recon.run (source_id, state, stop_reason, run_as_roles, started_by, received, counts) "
        b"values (%s, %s, %s, '{importer}', 'test', '{\"vm\": 3}', '{\"records\": 3, \"create\": 1}') returning id",
        (source, state, stop),
    ).fetchone()
    assert row is not None
    return int(str(row[0]))


def _record(
    conn: psycopg.Connection[tuple[object, ...]],
    source: int,
    run_id: int,
    key: str,
    status: str,
    *,
    rtype: str = "vm",
    decision: str | None = None,
) -> None:
    conn.execute(
        b"insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash, "
        b"first_seen_run, last_seen_run, last_changed_run, status, decision) "
        b"values (%s, %s, %s, '{}'::jsonb, sha256(%s::bytea), %s, %s, %s, %s, %s)",
        (source, rtype, key, key.encode(), run_id, run_id, run_id, status, decision),
    )


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[Setup]:
    """Unit A (Alpha Retail): one run waiting (no stop), one held by the safety stop, a source whose newest run failed
    after an older failure and a success; 5 records to review, 4 to link; 1 pair of duplicates; 4 data quality errors
    in 2 rules. Unit B (Zeta Health): one held and one failed run; 2 records to review and to link; 1 pair; 7 errors."""
    url = _new_database(postgres, "home_todo")
    e = build(url)

    async def scenario(api: Api) -> None:
        for name, org, headers in (
            ("shop-web", e.retail, ACTOR),
            ("SHOP web", e.retail, ACTOR),
            ("zeta-lab", e.health, ZETA_ACTOR),
            ("zeta lab", e.health, ZETA_ACTOR),
        ):
            body = {"class": "server", "name": name, "organization_id": org, "lifecycle": "active", "attrs": {}}
            reply = await api("POST", "/cis", body=body, headers=headers)
            assert reply.status == 201, reply.body

    run(Settings(database_url=url), scenario)
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup', 'home todo test')")
        waits = _source(conn, "retail-wait", e.retail)
        holds = _source(conn, "retail-hold", e.retail)
        fails = _source(conn, "retail-fail", e.retail)
        other = _source(conn, "health-src", e.health)
        other_fail = _source(conn, "health-fail", e.health)
        first = _run(conn, waits, "planned")
        _run(conn, holds, "planned", "the first run of a source waits for an administrator")
        _run(conn, fails, "failed")
        _run(conn, fails, "done")
        _run(conn, fails, "failed")
        b_run = _run(conn, other, "planned", "more than 10% of the records are missing")
        _run(conn, other_fail, "failed")
        # Unit A: to review: 2 unmatched, 1 ambiguous, 1 suppressed with no decision, 1 person (not an item, so not
        # to link); not to review: a suppressed record decided, a matched one. To link: the records with no item that
        # are not ignored (the 2 unmatched, the ambiguous and the suppressed ones); an ignored one and a person are not.
        _record(conn, waits, first, "vm-1", "unmatched")
        _record(conn, waits, first, "vm-2", "unmatched")
        _record(conn, waits, first, "vm-3", "ambiguous")
        _record(conn, waits, first, "vm-4", "suppressed")
        _record(conn, waits, first, "vm-5", "suppressed", decision="ignore")
        _record(conn, waits, first, "vm-6", "matched", decision="ignore")
        _record(conn, waits, first, "ann", "unmatched", rtype="person", decision="ignore")
        _record(conn, other, b_run, "zeta-vm-1", "unmatched")
        _record(conn, other, b_run, "zeta-vm-2", "conflict")
        # The last data quality run: today; an older day does not count.
        conn.execute(
            b"insert into reporting.quality_run (state, started_at, finished_at) values ('done', now(), now())"
        )
        today = datetime.datetime.now(datetime.UTC).date()
        for rule, org, day, checked, errors in (
            ("application-without-owner", e.retail, today, 5, 3),
            ("server-without-location", e.retail, today, 4, 1),
            ("virtual-machine-without-host", e.retail, today, 2, 0),
            ("application-without-owner", e.health, today, 9, 7),
            ("application-without-owner", e.retail, today - datetime.timedelta(days=3), 5, 5),
        ):
            conn.execute(
                b"insert into reporting.quality_daily (rule_id, day, org_id, checked, errors) "
                b"select r.id, %s, %s, %s, %s from reporting.quality_rule r where r.code = %s",
                (day, org, checked, errors, rule),
            )
    yield Setup(url, e)


def ok(reply: Answer) -> dict[str, object]:
    assert reply.status == 200, (reply.status, reply.body)
    return as_dict(reply.body)


def listed(body: dict[str, object], key: str) -> list[dict[str, object]]:
    found = body[key]
    assert isinstance(found, list)
    return [as_dict(x) for x in found]


async def old_pages(api: Api, who: str | None) -> dict[str, object]:
    """The counts the pages of today show, for the same caller."""
    runs = ok(await api("GET", "/sync-runs?needs_action=true&limit=200", token=who))
    assert runs["more"] is False
    items = listed(runs, "items")
    review = ok(await api("GET", "/sync-review?limit=200", token=who))
    link = ok(await api("GET", "/source-records?filter=to_link&limit=200", token=who))
    assert review["more"] is False and link["more"] is False
    pairs = ok(await api("GET", "/reports/duplicates", token=who))
    quality = ok(await api("GET", "/quality/summary", token=who))
    in_error = [r for r in listed(quality, "rules") if int(str(r["errors"] or 0)) > 0]
    return {
        "runs": {
            "waiting": sum(1 for r in items if r["state"] != "failed" and r["stop_reason"] is None),
            "held": sum(1 for r in items if r["state"] != "failed" and r["stop_reason"] is not None),
            "failed": sum(1 for r in items if r["state"] == "failed"),
        },
        "to_review": len(listed(review, "items")),
        "to_link": len(listed(link, "items")),
        "duplicates": pairs["total"],
        "errors": quality["errors"],
        "rules": len(in_error),
        "day": quality["day"],
    }


def counts(todo: dict[str, object]) -> dict[str, object]:
    quality = as_dict(todo["quality"])
    return {
        "runs": todo["runs"],
        "to_review": todo["to_review"],
        "to_link": todo["to_link"],
        "duplicates": todo["duplicates"],
        "errors": quality["errors"],
        "rules": quality["rules"],
        "day": quality["day"],
    }


def test_each_unit_counts_its_own_and_the_counts_equal_the_old_pages(estate: Setup, key: TestKey) -> None:
    e = estate.e
    alma = token(key, "alma", "importer")
    zelda = token(key, "zelda", "importer")

    async def scenario(api: Api) -> None:
        reply = await api("GET", "/home/todo", token=alma)
        assert_no_leak(e, "todo of alma", reply)
        mine = ok(reply)
        assert mine["runs"] == {"waiting": 1, "held": 1, "failed": 1}
        assert (mine["to_review"], mine["to_link"], mine["duplicates"]) == (5, 4, 1)
        quality = as_dict(mine["quality"])
        assert (quality["errors"], quality["rules"]) == (4, 2)
        assert quality["worst"] == {"code": "application-without-owner", "name": "Active application with no owner",
                                    "errors": 3}  # fmt: skip
        assert counts(mine) == await old_pages(api, alma)

        theirs = ok(await api("GET", "/home/todo", token=zelda))
        assert theirs["runs"] == {"waiting": 0, "held": 1, "failed": 1}
        assert (theirs["to_review"], theirs["to_link"], theirs["duplicates"]) == (2, 2, 1)
        assert as_dict(theirs["quality"])["errors"] == 7 and as_dict(theirs["quality"])["rules"] == 1
        assert counts(theirs) == await old_pages(api, zelda)

        # A reader with no write access reads no run and no record of a source, but the items of their scope.
        reader = token(key, "ivan", "it-manager")
        assert counts(ok(await api("GET", "/home/todo", token=reader))) == await old_pages(api, reader)

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_with_sign_in_off_everything_counts(estate: Setup) -> None:
    async def scenario(api: Api) -> None:
        todo = ok(await api("GET", "/home/todo"))
        assert todo["runs"] == {"waiting": 1, "held": 2, "failed": 2}
        assert (todo["to_review"], todo["to_link"], todo["duplicates"]) == (7, 6, 2)
        assert as_dict(todo["quality"])["errors"] == 11
        assert worst_of(todo) == ("application-without-owner", 10)
        assert counts(todo) == await old_pages(api, None)

    run(Settings(database_url=estate.url), scenario)


def worst_of(todo: dict[str, object]) -> tuple[object, object]:
    worst = as_dict(as_dict(todo["quality"])["worst"])
    return worst["code"], worst["errors"]


def test_before_any_data_quality_run_the_quality_is_empty(postgres: Postgres) -> None:
    url = _new_database(postgres, "home_todo_empty")

    async def scenario(api: Api) -> None:
        todo = ok(await api("GET", "/home/todo"))
        assert todo["quality"] == {"day": None, "errors": 0, "rules": 0, "worst": None}
        assert todo["runs"] == {"waiting": 0, "held": 0, "failed": 0}
        assert (todo["to_review"], todo["to_link"], todo["duplicates"]) == (0, 0, 0)

    run(Settings(database_url=url), scenario)


def test_a_failed_run_needs_action_only_while_it_is_the_newest_of_its_source(estate: Setup) -> None:
    async def scenario(api: Api) -> None:
        runs = listed(ok(await api("GET", "/sync-runs?needs_action=true&source=retail-fail")), "items")
        every = listed(ok(await api("GET", "/sync-runs?source=retail-fail")), "items")
        assert [r["state"] for r in every] == ["failed", "done", "failed"]
        assert [r["id"] for r in runs] == [every[0]["id"]]
        # The source runs again and succeeds: its failure no longer needs anyone.
        with psycopg.connect(estate.url) as conn:
            conn.execute(
                b"insert into recon.run (source_id, state, run_as_roles, started_by) "
                b"select s.id, 'done', '{importer}', 'test' from recon.source s where s.code = 'retail-fail'"
            )
        assert listed(ok(await api("GET", "/sync-runs?needs_action=true&source=retail-fail")), "items") == []
        assert as_dict(ok(await api("GET", "/home/todo"))["runs"])["failed"] == 1
        # With a state, both filters hold.
        held = ok(await api("GET", "/sync-runs?needs_action=true&state=planned"))
        assert {r["source"] for r in listed(held, "items")} == {"retail-wait", "retail-hold", "health-src"}

    run(Settings(database_url=estate.url), scenario)


def test_the_counts_on_the_large_seed_are_cheap_enough_never_to_be_compiled(postgres: Postgres) -> None:
    """docs/data-access.md rule 7: on the large seed (about 5,000 items), the estimated cost of the statement stays
    under `jit_above_cost` (a compiled plan costs more time than the statement), as the owner and as a scoped caller."""
    url = _new_database(postgres, "home_todo_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        conn.execute(b"analyze")
        row = conn.execute(b"select current_setting('jit_above_cost')::float").fetchone()
        assert row is not None
        limit = float(str(row[0]))
        orgs = conn.execute(b"select array_agg(id)::text from party.party where kind = 'organization'").fetchone()
        assert orgs is not None
        for who in ("owner", "scoped"):
            with conn.transaction():
                if who == "scoped":
                    conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs[0],))
                    conn.execute(b"select set_config('cairn.write_orgs', %s, true)", (orgs[0],))
                    conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                    conn.execute(b"set local role cairn_scoped")
                plan = conn.execute(b"explain (format json) " + store.HOME_TODO.encode(), {"class": None}).fetchone()
                assert plan is not None
                cost = float(plan[0][0]["Plan"]["Total Cost"])
                assert cost < limit, (who, cost, limit)
                answer = conn.execute(store.HOME_TODO.encode(), {"class": None}).fetchone()
                assert answer is not None and int(str(as_dict(answer[0])["duplicates"])) >= 0
