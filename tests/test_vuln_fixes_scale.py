"""Fixed versions and patches at the scale of the design (phase 5 step 9, ADR 0047), on the generated data of step 4
(tests/test_vuln_match_scale.py without its filler: 2,000 hosts, 100,000 installs of 50,000 versions, 20,000
advisories, about 200,000 open exposures), with advisories of a vendor on top: one per 4 advisories of the feed (5,000),
each delivering the fixed version of every range of its advisories.

Then: the list of advisories the items miss (`GET /patches`) as the owner and as a scoped caller, the items that miss
the first one (`GET /patches/items`), and the fixes of one host (`GET /cis/{ci_id}/fixes`). The whole test takes well
under a minute. Set CAIRN_VULN_FIXES_EXPLAIN to a file name to keep the times and the plans (auto_explain).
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

from cairn import migrate
from test_vuln_match_scale import SETUP

# Timed against limits: under pytest-xdist the scale tests share one worker, so they never compete with each other.
pytestmark = pytest.mark.xdist_group("scale")

# Seconds. Generous: see the times in the pull request and in docs/data-access.md.
LIMITS = {"patches": 10.0, "patches_scoped": 10.0, "patches_vuln": 5.0, "items": 5.0, "fixes": 2.0}

PATCHES = """
insert into vuln.patch (feed, code, url, released)
select 'osv-maven', 'GENSA-2090:' || p, 'https://example.org/advisories/' || p,
       '2026-01-01'::timestamptz + p * interval '1 hour'
from generate_series(0, 4999) p;
insert into vuln.patch_fix (patch_id, affected_id, fixed_version)
select p.id, a.id, r.fixed
from vuln.affected a
join vuln.affected_range r on r.affected_id = a.id
join vuln.patch p on p.feed = 'osv-maven' and p.code = 'GENSA-2090:' || ((substr(a.doc_key, 5)::int - 1) / 4)
where a.doc_key like 'GEN-%';
"""


def test_patches_and_fixes_answer_within_the_limits(postgres: Postgres) -> None:
    name = f"vuln_fixes_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    for sql in (SETUP, PATCHES):
        with psycopg.connect(url) as conn:
            conn.execute(sql.encode())  # constant SQL: several statements, no parameter
    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.run_match(true)")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
        host = conn.execute(b"select id, org_id from cmdb.ci where name = 'gen-host-0000'").fetchone()
        fixes = conn.execute(b"select count(*) from vuln.patch_fix").fetchone()
    assert host is not None and fixes is not None and fixes[0] == 100_000

    explain = os.environ.get("CAIRN_VULN_FIXES_EXPLAIN")
    notes: list[str] = []
    times: dict[str, float] = {}

    def timed(step: str, sql: bytes, params: tuple[object, ...] = (), scoped: bool = False) -> object:
        with psycopg.connect(url) as conn:
            if explain:
                conn.add_notice_handler(lambda d: notes.append(f"[{step}] {d.message_primary or ''}"))
                conn.execute(b"load 'auto_explain'")
                conn.execute(b"set auto_explain.log_min_duration = 50")
                conn.execute(b"set auto_explain.log_nested_statements = on")
                conn.execute(b"set auto_explain.log_analyze = on")
                conn.execute(b"set auto_explain.log_buffers = on")
                conn.execute(b"set auto_explain.log_level = notice")
            if scoped:
                conn.execute(b"select set_config('cairn.read_orgs', %s, true)", ("{" + str(host[1]) + "}",))
                conn.execute(b"set local role cairn_scoped")
            start = time.perf_counter()
            found = conn.execute(sql, params).fetchone()
            times[step] = time.perf_counter() - start
        assert found is not None
        return found[0]

    page = timed("patches", b"select vuln.patches_json(null, null, null, 50, 0)")
    assert isinstance(page, dict) and page["total"] >= 2_000 and page["items_missing"] >= 1_000
    scoped = timed("patches_scoped", b"select vuln.patches_json(null, null, null, 50, 0)", scoped=True)
    assert isinstance(scoped, dict) and scoped["total"] == page["total"]
    top = page["items"][0]
    by_vuln = timed("patches_vuln", b"select vuln.patches_json(null, 'CVE-2090-000001', null, 50, 0)", scoped=True)
    assert isinstance(by_vuln, dict) and [p["code"] for p in by_vuln["items"]] == ["GENSA-2090:0"]
    items = timed("items", b"select vuln.patch_items_json(%s, null, 50, 0)", (top["code"],), scoped=True)
    assert isinstance(items, dict) and items["total"] == top["items"]
    found = timed("fixes", b"select vuln.ci_fixes_json(%s)", (host[0],), scoped=True)
    assert isinstance(found, dict) and found["open"] >= 1 and len(found["patches"]) >= 1
    assert all(p["upgrade_to"] is not None for p in found["packages"])

    if explain:
        lines = [f"{k}: {v:.3f} s" for k, v in times.items()]
        Path(explain).write_text("\n".join(lines) + "\n\n" + "\n\n".join(notes), encoding="utf-8")
    for step, limit in LIMITS.items():
        assert times[step] < limit, (step, times)
