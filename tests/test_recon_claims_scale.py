"""Reconciliation, step 3: what claims cost on the large seed (ADR 0030, migration 0034).

The large seed (about 5,000 items, docs/data-access.md) is loaded. Then:

- the cost the claim triggers add to a write of items by a person: one item at a time (100 updates, each in its own
  change set, as PATCH does) and 2,000 items in one statement (as a CSV import), with the triggers on and off;
- the cost they add to 2,000 items changed in one statement by a sync (origin `sync`: no claim is written);
- the backfill of migration 0034 on the history of the large seed;
- the explain panel of an item, as a trusted caller and as a scoped caller.

The limits are wide on purpose: they catch a plan that goes wrong, not a few percent. Set CAIRN_CLAIMS_EXPLAIN to a
file name to keep the times and the plan of the explain panel.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import os
import time
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import demo, migrate

# Timed against limits: under pytest-xdist the scale tests share one worker, so they never compete with each other.
pytestmark = pytest.mark.xdist_group("scale")

SINGLE_UPDATES = 100
# Milliseconds the triggers may add to one write of one item, on average; seconds for 2,000 items in one statement.
EXTRA_PER_WRITE_MS = 20.0
BULK_S = 10.0
BACKFILL_S = 30.0
PANEL_MS = 500.0

BEGIN = "select cmdb.begin_change('olga', 'claims cost', gen_random_uuid(), null, 'api')"
BEGIN_SYNC = "select cmdb.begin_change('vcenter', 'claims cost', gen_random_uuid(), null, 'sync')"
TRIGGERS = ("ci_9_claims_insert", "ci_9_claims_update")


@pytest.fixture(scope="module")
def large(postgres: Postgres) -> str:
    name = f"claims_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
    return url


def _single_writes(url: str, triggers: bool) -> float:
    """Average ms of a write of one item, each in its own transaction and change set (as PATCH /cis/{id})."""
    with psycopg.connect(url) as conn:
        ids = [
            r[0]
            for r in conn.execute(
                b"select id from cmdb.ci where name like 'demo-big-srv-%%' order by name limit %s", (SINGLE_UPDATES,)
            ).fetchall()
        ]
    total = 0.0
    with psycopg.connect(url) as conn:
        for n, ci in enumerate(ids):
            with conn.transaction():
                if not triggers:
                    for t in TRIGGERS:
                        conn.execute(f"alter table cmdb.ci disable trigger {t}".encode())
                conn.execute(BEGIN.encode())
                start = time.perf_counter()
                conn.execute(
                    b"update cmdb.ci set attrs = attrs || jsonb_build_object('cpu_count', %s::int), "
                    b"criticality = 'low' where id = %s",
                    (n + (100 if triggers else 200), ci),
                )
                total += time.perf_counter() - start
                if not triggers:
                    for t in TRIGGERS:
                        conn.execute(f"alter table cmdb.ci enable trigger {t}".encode())
    return total * 1000 / len(ids)


def _bulk_write(url: str, triggers: bool, begin: str = BEGIN) -> float:
    """Seconds to change 2,000 virtual machines in one statement (as a CSV import, or a sync with BEGIN_SYNC); rolled
    back."""
    with psycopg.connect(url) as conn:
        if not triggers:
            for t in TRIGGERS:
                conn.execute(f"alter table cmdb.ci disable trigger {t}".encode())
        conn.execute(begin.encode())
        start = time.perf_counter()
        cur = conn.execute(
            b"update cmdb.ci set attrs = attrs || '{\"cpu_count\": 3}', lifecycle = 'active' "
            b"where id in (select id from cmdb.ci where name like 'demo-big-vm-%' order by name limit 2000)"
        )
        took = time.perf_counter() - start
        assert cur.rowcount == 2000
        conn.rollback()
    return took


def test_the_cost_of_claims_on_writes_by_hand(large: str) -> None:
    report: list[str] = []
    _single_writes(large, True)  # warm the cache
    on = _single_writes(large, True)
    off = _single_writes(large, False)
    report.append(f"-- one item per statement: {on:.2f} ms with claims, {off:.2f} ms without ({on - off:+.2f} ms)")
    assert on - off < EXTRA_PER_WRITE_MS, report
    bulk_on = _bulk_write(large, True)
    bulk_off = _bulk_write(large, False)
    report.append(f"-- 2,000 items in one statement: {bulk_on:.2f} s with claims, {bulk_off:.2f} s without")
    assert bulk_on < BULK_S, report
    sync_on = _bulk_write(large, True, BEGIN_SYNC)
    sync_off = _bulk_write(large, False, BEGIN_SYNC)
    report.append(f"-- 2,000 items in one statement by a sync: {sync_on:.2f} s with claims, {sync_off:.2f} s without")
    assert sync_on < BULK_S, report

    # Every write was by a person: the fields it changed are claimed, and no other.
    with psycopg.connect(large) as conn:
        row = conn.execute(
            b"select count(*) filter (where x.actor = 'olga'), count(*) from recon.ci_attr_claim x "
            b"where x.attr = 'criticality'"
        ).fetchone()
    assert row is not None and row[0] == SINGLE_UPDATES

    # The backfill of the migration, on the history of the large seed (written with the origin `api`).
    with psycopg.connect(large) as conn:
        before = conn.execute(b"select count(*) from recon.ci_attr_claim").fetchone()
        conn.execute(b"delete from recon.ci_attr_claim")
        start = time.perf_counter()
        written = conn.execute(b"select recon.backfill_manual_claims()").fetchone()
        took = time.perf_counter() - start
        conn.rollback()
    assert before is not None and written is not None and written[0] > 5_000
    report.append(f"-- backfill: {written[0]} claims in {took:.2f} s ({before[0]} claims before)")
    assert took < BACKFILL_S, report

    # The explain panel of a server, as a trusted caller and as a scoped caller of its organization.
    sql = b"select recon.ci_sources_json((select id from cmdb.ci where name = 'demo-big-srv-0001'))"
    sql_org = b"select org_id from cmdb.ci where name = 'demo-big-srv-0001'"
    for who in ("trusted", "scoped"):
        with psycopg.connect(large) as conn:
            if who == "scoped":
                # As rights.set_caller sets it for a unit that reads the server's organization (migration 0016).
                scope = "{" + str(conn.execute(sql_org).fetchone()[0]) + "}"  # type: ignore[index]
                for setting in ("cairn.read_orgs", "cairn.covered_orgs"):
                    conn.execute(b"select set_config(%s, %s, true)", (setting, scope))
                conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                conn.execute(b"set local role cairn_scoped")
            conn.execute(sql).fetchone()
            start = time.perf_counter()
            panel = conn.execute(sql).fetchone()
            ms = (time.perf_counter() - start) * 1000
            plan = conn.execute(b"explain (analyze, buffers) " + sql).fetchall()
            conn.rollback()
        assert panel is not None and panel[0] is not None, who
        report.append(f"-- explain panel, {who}: {ms:.1f} ms\n" + "\n".join(r[0] for r in plan))
        assert ms < PANEL_MS, report

    out = os.environ.get("CAIRN_CLAIMS_EXPLAIN")
    if out:
        Path(out).write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))  # noqa: T201 (the numbers for the pull request)
