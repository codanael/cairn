"""Phase 9, step 2, part 2: the slow screens at 50,000 items stay cheap (migration 0090).

Each test runs on a small seed whose form shows the problem, and counts work, not time (docs/testing.md).

- CVE list: the open exposures were copied to a temporary file (a materialized step) and read three times; now one
  pass reads them. With a work memory of 64 kB, 12,000 exposures do not fit in memory: the old function wrote
  hundreds of pages to temporary files, the new one writes none.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time
from collections.abc import Iterator
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import migrate

pytestmark = pytest.mark.xdist_group("slow_screens")


@pytest.fixture(scope="module")
def url(postgres: Postgres) -> Iterator[str]:
    name = f"slow_screens_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    db = f"{base}&dbname={name}"
    assert migrate.migrate(db)
    with psycopg.connect(db) as conn:
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle) "
            b"select k.id, 'item-' || i, 'active' from cmdb.ci_class k cross join generate_series(1, 2000) i "
            b"where k.code = 'application'"
        )
        conn.execute(
            b"insert into vuln.vulnerability (code, severity) "
            b"select 'CVE-2099-' || (1000 + v), 'high' from generate_series(1, 300) v"
        )
        # 40 exposed items of 2,000, each on all 300 vulnerabilities.
        conn.execute(
            b"insert into vuln.exposure (ci_id, vuln_id, org_id, to_check, exact) "
            b"select c.id, v.id, c.org_id, false, true "
            b"from (select id, org_id from cmdb.ci order by name limit 40) c cross join vuln.vulnerability v"
        )
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute(b"analyze")
    yield db


def test_the_cve_list_writes_no_temporary_file(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"set work_mem = '64kB'")
        conn.execute(b"set max_parallel_workers_per_gather = 0")
        sql = b"select vuln.vulnerabilities_json(null, null, false, null, null, 'all', null, 50, 0)"
        row = conn.execute(b"explain (analyze, buffers, format json) " + sql).fetchone()
        assert row is not None
        plan: dict[str, Any] = row[0][0]["Plan"]
        assert int(plan.get("Temp Written Blocks", 0)) == 0, plan
        page = conn.execute(sql).fetchone()
    assert page is not None
    assert page[0]["total"] == 300 and page[0]["items_exposed"] == 40 and len(page[0]["items"]) == 50
