"""Phase 7, step 4: events cost nothing on the write path of cmdb (migration 0082, ADR 0070; docs/data-access.md).

On the large seed (about 5,800 items):

- one statement that updates 2,000 items, with its change set, costs the same with and without the migration (the
  flag and its partial index of cmdb.change_set dropped in the transaction): the margin of the other write tests, at
  most 30 % and 1 second more;
- one pass of the collector reads that change set and makes its 2,000 `ci.updated` events in a few seconds, reading
  history from the start of the change set on (BRIN on valid_from), not the whole history.

Set CAIRN_NOTIFY_WRITES to a file name to keep the times.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import os
import time
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("psycopg",):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate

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
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"select notify.collect(100000)")  # the change sets of the seed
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


def test_the_collector_reads_history_from_the_start_of_its_change_sets(large: str) -> None:
    """The history read by cmdb.events_of starts at the oldest change set given: for a new change set, a bitmap scan
    of the BRIN index on valid_from, never a scan of the whole history table."""
    with psycopg.connect(large) as conn:
        conn.execute(b"select cmdb.begin_change('olga', 'one more change')")
        row = conn.execute(b"select id, at from cmdb.change_set where id = cmdb.current_change_set()").fetchone()
        assert row is not None
        plan = conn.execute(
            b"explain (format json) select h.ci_id from cmdb.ci_history h "
            b"where h.valid_from >= %s and h.change_set_id = any (%s)",
            (row[1], [row[0]]),
        ).fetchone()
    assert plan is not None
    text = str(plan[0])
    assert "ci_history_time" in text and "Seq Scan" not in text, text
