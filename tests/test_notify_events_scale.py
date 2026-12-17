"""Phase 7, step 4: events cost nothing on the write path of cmdb (migration 0082, ADR 0070; docs/data-access.md).

On the large seed (about 5,800 items):

- one statement that updates 2,000 items, with its change set, costs the same with and without the migration (the
  flag and its partial index of cmdb.change_set dropped in the transaction): the margin of the other write tests, at
  most 30 % and 1 second more;
- one pass of the collector reads that change set and makes its 2,000 `ci.updated` events in a few seconds, reading
  history from the start of the change set on (BRIN on valid_from), not the whole history. The history of the seed
  is moved two hours back first: on a real estate it is older than the hour that cmdb.events_of reads before its
  oldest change set.

Set CAIRN_NOTIFY_WRITES to a file name to keep the times.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("psycopg",):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from test_notify_triggers import listen_to_everything

pytestmark = pytest.mark.xdist_group("scale")

WRITE_MARGIN = 1.30  # the margin of docs/data-access.md: at most 30 % (and 1 second) more for 2,000 items
WRITE_SLACK_S = 1.0
BULK_S = 15.0
COLLECT_S = 30.0  # about 3 times what a developer machine measures, for a busy CI runner
UPDATE_2000 = (
    b"update cmdb.ci set attrs = attrs || '{\"cpu_count\": 3}', lifecycle = 'active' "
    b"where id in (select id from cmdb.ci where name like 'demo-big-vm-%' order by name limit 2000)"
)


@pytest.fixture(scope="module")
def large(postgres: Postgres) -> str:
    name = f"notify_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    listen_to_everything(url)  # since migration 0084, an event is built only when an enabled trigger listens to it
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"select notify.collect(100000)")  # the change sets of the seed
        # A real estate has its history from long before the change sets the collector reads. The seed was written a
        # moment ago, inside the hour that cmdb.events_of reads before its oldest change set: move the seed back two
        # hours, then rewrite the tables so the BRIN indexes on valid_from are whole again.
        conn.execute(b"update cmdb.change_set set at = at - interval '2 hours'")
        for table in (b"cmdb.ci_history", b"cmdb.ci_rel_history"):
            conn.execute(
                b"update " + table + b" set valid_from = valid_from - interval '2 hours', "
                b"valid_to = case when valid_to = 'infinity' then valid_to else valid_to - interval '2 hours' end"
            )
        conn.execute(b"vacuum (full, analyze) cmdb.change_set, cmdb.ci_history, cmdb.ci_rel_history")
        conn.execute(b"analyze")
    return url


def _bulk(url: str, migrated: bool) -> float:
    """Seconds for a change set and one statement that updates 2,000 items; rolled back."""
    with psycopg.connect(url) as conn:
        if not migrated:
            conn.execute(b"drop index cmdb.change_set_events_pending")
            conn.execute(b"alter table cmdb.change_set drop column events_pending")
        start = time.perf_counter()
        conn.execute(b"select cmdb.begin_change('olga', 'events cost', gen_random_uuid(), null, 'api')")
        cur = conn.execute(UPDATE_2000)
        took = time.perf_counter() - start
        assert cur.rowcount == 2000
        conn.rollback()
    return took


def test_a_write_of_2000_items_costs_the_same_with_and_without_the_migration(large: str) -> None:
    report: list[str] = []
    _bulk(large, True)  # warm the cache
    # The best of three runs each, so one slow run of the machine does not decide.
    with_events = min(_bulk(large, True) for _ in range(3))
    without = min(_bulk(large, False) for _ in range(3))
    report.append(f"-- update of 2,000 items: {with_events:.2f} s with migration 0082, {without:.2f} s without")

    # The same write, committed, then one pass of the collector.
    with psycopg.connect(large) as conn:
        conn.execute(b"select cmdb.begin_change('olga', 'events cost', gen_random_uuid(), null, 'api')")
        conn.execute(UPDATE_2000)
    with psycopg.connect(large) as conn:
        start = time.perf_counter()
        row = conn.execute(b"select notify.collect(100)").fetchone()
        took = time.perf_counter() - start
    assert row is not None
    done = row[0]
    report.append(f"-- one pass of the collector for that change set: {took:.2f} s, {done}")
    out = os.environ.get("CAIRN_NOTIFY_WRITES")
    if out:
        Path(out).write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))
    assert with_events < BULK_S, report
    assert with_events <= without * WRITE_MARGIN + WRITE_SLACK_S, report
    assert done["changes"] == 1 and done["by_type"].get("ci.updated") == 2000, done
    assert took < COLLECT_S, report


def _plans(diag: psycopg.errors.Diagnostic, into: list[dict[str, Any]]) -> None:
    """Keep the plans that auto_explain sends to the client (`duration: ... plan:` and the plan in JSON)."""
    text = diag.message_primary or ""
    if "plan:" in text:
        into.append(json.loads(text.split("plan:", 1)[1]))


def _nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def test_the_collector_reads_history_from_the_start_of_its_change_sets(large: str) -> None:
    """The real statement of cmdb.events_of, planned by the server with its own bound (the oldest change set, an hour
    earlier): a bitmap scan of the BRIN index on valid_from, never a scan of the whole history table, and cheap enough
    that JIT never starts. auto_explain logs the plans of the statements inside the function, so the test reads what
    the collector runs, not a copy of its SQL."""
    plans: list[dict[str, Any]] = []
    with psycopg.connect(large) as conn:
        conn.add_notice_handler(lambda diag: _plans(diag, plans))
        jit_above_cost = conn.execute(b"select current_setting('jit_above_cost')::float").fetchone()
        assert jit_above_cost is not None
        conn.execute(b"select cmdb.begin_change('olga', 'one more change', null, null, 'api')")
        row = conn.execute(
            b"update cmdb.ci set attrs = attrs || '{\"cpu_count\": 5}' "
            b"where id = (select id from cmdb.ci where name like 'demo-big-vm-%' order by name limit 1) "
            b"returning cmdb.current_change_set()"
        ).fetchone()
        assert row is not None
        conn.execute(b"load 'auto_explain'")
        conn.execute(b"set local auto_explain.log_min_duration = 0")
        conn.execute(b"set local auto_explain.log_nested_statements = on")
        conn.execute(b"set local auto_explain.log_format = json")
        conn.execute(b"set local client_min_messages = log")
        found = conn.execute(b"select type from cmdb.events_of(%s)", ([row[0]],)).fetchall()
        conn.execute(b"reset client_min_messages")
        conn.rollback()
    assert found == [("ci.updated",)], found
    reads = [p for p in plans if any(n.get("Relation Name") == "ci_history" for n in _nodes(p["Plan"]))]
    assert reads, plans  # the statement of the function that reads the history
    for plan in reads:
        nodes = list(_nodes(plan["Plan"]))
        scans = [(n["Node Type"], n.get("Index Name")) for n in nodes if n.get("Relation Name") == "ci_history"]
        assert ("Seq Scan", None) not in scans, plan
        assert any(n.get("Index Name") == "ci_history_time" for n in nodes), plan
        assert plan["Plan"]["Total Cost"] < jit_above_cost[0], plan
