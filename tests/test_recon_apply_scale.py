"""Reconciliation, step 4: the first load of 100,000 records is applied within the time limit (ADR 0031).

The large seed (about 5,000 items, docs/data-access.md) is loaded, then the run of 100,000 generated records of
`test_recon_match_scale` (400 servers by serial number, 2,100 virtual machines by host name, 97,500 new virtual machines
with two identifiers and a CPU count). The source is approved, and the job `recon.run` maps, matches, plans and applies
the run with a worker, in batches of 1,000, as the job does in production. The design aims at 30 minutes for a first
load; the limit of the test is that. Set CAIRN_RECON_APPLY_TIMES to a file name to keep the time and the counts.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from test_recon_match import process
from test_recon_match_scale import RECORDS, SETUP

# The longest test (minutes): a worker of its own under pytest-xdist, started first (tests/conftest.py), so the
# rest of the suite runs beside it. Its limit (30 minutes) leaves room for the other tests that share the CPUs.
pytestmark = pytest.mark.xdist_group("scale_apply")

LIMIT_S = 30 * 60.0


def test_100k_first_load_is_applied_within_the_limit(postgres: Postgres) -> None:
    name = f"recon_apply_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        conn.execute(SETUP.replace("RECORDS", str(RECORDS)).encode())  # constant SQL: several statements, no parameter
        conn.execute(b"update recon.source set first_run_approved = true where code = 'scale'")
        found = conn.execute(
            b"insert into jobs.job (kind, payload, created_by) "
            b"select 'recon.run', jsonb_build_object('run_id', r.id), 'test' from recon.run r "
            b"join recon.source s on s.id = r.source_id where s.code = 'scale' returning (payload ->> 'run_id')::bigint"
        ).fetchone()
        items_before = conn.execute(b"select count(*) from cmdb.ci").fetchone()
    assert found is not None and items_before is not None
    rid = found[0]

    start = time.perf_counter()
    assert asyncio.run(process(url)) == 1
    elapsed = time.perf_counter() - start

    with psycopg.connect(url) as conn:
        state, counts, batches = conn.execute(
            b"select state, counts, batches from recon.run where id = %s", (rid,)
        ).fetchone() or (None, None, None)
        items_after = conn.execute(b"select count(*) from cmdb.ci").fetchone()
        sync_versions = conn.execute(
            b"select count(*) from cmdb.ci_history h join cmdb.change_set c on c.id = h.change_set_id "
            b"where c.origin = 'sync'"
        ).fetchone()
    times = os.environ.get("CAIRN_RECON_APPLY_TIMES")
    if times:
        Path(times).write_text(
            json.dumps({"seconds": round(elapsed, 1), "counts": counts, "batches": batches}, indent=2) + "\n",
            encoding="utf-8",
        )
    assert state == "done", (state, counts)
    assert isinstance(counts, dict)
    assert counts["created"] >= 97_000 and counts["failed"] == 0, counts
    assert items_after is not None and items_after[0] == items_before[0] + counts["created"]
    # One version per new item: its identifiers are written in the same change set.
    assert sync_versions is not None and sync_versions[0] >= counts["created"]
    assert elapsed < LIMIT_S, (elapsed, counts)
