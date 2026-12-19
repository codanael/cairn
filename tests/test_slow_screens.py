"""Phase 9, step 2, part 2: the slow screens at 50,000 items stay cheap (migration 0090).

Each test runs on a small seed whose form shows the problem, and counts work, not time (docs/testing.md).

- CVE list: the open exposures were copied to a temporary file (a materialized step) and read three times; now one
  pass reads them. With a work memory of 64 kB, 12,000 exposures do not fit in memory: the old function wrote
  hundreds of pages to temporary files, the new one writes none.
- Single points of failure (cmdb.ha_eval): the application step looked each instance up in two earlier steps by a
  nested loop, and `fh` joined the placements to the lost hosts the same way. With a work memory of 64 kB those
  steps live on disk, and every loop read them again: thousands of temporary pages for 100 servers.
- Software list (vuln.packages_json): the versions and items of every package were counted, by a sort of all the
  lines of software, to show one page. Now only the packages of the page count them: no sort spills to disk.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import migrate

LIMIT_TEMP_READ = 1000
LIMIT_SORT_READ = 100
LIMIT_JOIN_FILTER = 1000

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
        # 100 servers, 1,000 instances (ten on each server), 500 applications (two instances each).
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs) "
            b"select k.id, k.code || '-' || i, 'active', "
            b"       case when k.code = 'application_instance' then '{\"ha_mode\": \"active_active\"}'::jsonb "
            b"            else '{}'::jsonb end "
            b"from cmdb.ci_class k cross join lateral generate_series(1, case k.code when 'server' then 100 "
            b"     when 'application_instance' then 1000 else 500 end) i "
            b"where k.code in ('server', 'application_instance') or (k.code = 'application' and i <= 500)"
        )
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
            b"select t.id, w.id, h.id from cmdb.ci w join cmdb.ci h "
            b"on h.name = 'server-' || (substr(w.name, 22)::int % 100 + 1) "
            b"cross join cmdb.rel_type t where t.code = 'runs_on' and w.name like 'application_instance-%' "
            b"union all "
            b"select t.id, a.id, w.id from cmdb.ci w join cmdb.ci a "
            b"on a.name = 'application-' || ((substr(w.name, 22)::int + 1) / 2) "
            b"cross join cmdb.rel_type t where t.code = 'contains' and w.name like 'application_instance-%'"
        )
        # 200 packages with 3 versions, 200 lists of 100 lines each (20,000 lines of software).
        conn.execute(
            b"insert into vuln.package (ecosystem, namespace, name, purl_base, scheme) "
            b"select 'maven', 'org.demo', 'lib-' || i, 'pkg:maven/org.demo/lib-' || i, 'maven' "
            b"from generate_series(1, 200) i"
        )
        conn.execute(
            b"insert into vuln.package_version (package_id, version, key_rev) "
            b"select p.id, v, 1 from vuln.package p cross join generate_series(1, 3) v"
        )
        conn.execute(
            b"insert into vuln.software_list (source_id, record_id, run_id, kind, subject_ci_id, org_id, doc_hash, "
            b"item_count, unidentified_count, received_by) "
            b"select 1, l, 1, 'sbom', c.id, c.org_id, '\\x00', 100, 0, 'test' "
            b"from generate_series(1, 200) l join lateral "
            b"(select id, org_id from cmdb.ci where name = 'item-' || l) c on true"
        )
        conn.execute(
            b"insert into vuln.list_ci (list_id, ci_id, org_id, via) "
            b"select l.id, l.subject_ci_id, l.org_id, 'subject' from vuln.software_list l"
        )
        conn.execute(
            b"insert into vuln.software_item (list_id, item_key, package_id, package_version_id, licences) "
            b"select l.id, 'v' || v.id, v.package_id, v.id, array['MIT'] "
            b"from vuln.software_list l cross join generate_series(1, 100) k "
            b"join vuln.package_version v "
            b"on v.id = (select min(id) from vuln.package_version) + ((l.id * 37 + k * 61) % 600)"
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


def _join_filter_rows_per_call(url: str, search: str | None, scoped: bool, calls: int = 8) -> list[int]:
    """Rows that the joins of each call of the CVE list test and drop, on one connection (auto_explain, counted)."""
    notes: list[str] = []
    with psycopg.connect(url) as conn:
        conn.add_notice_handler(lambda d: notes.append(d.message_primary or ""))
        conn.execute(b"load 'auto_explain'")
        for setting in (b"log_min_duration = 0", b"log_nested_statements = on", b"log_format = json",
                        b"log_analyze = on", b"log_timing = off", b"log_level = notice"):  # fmt: skip
            conn.execute(b"set auto_explain." + setting)
        if scoped:
            row = conn.execute(b"select org_id from cmdb.ci limit 1").fetchone()
            assert row is not None
            conn.execute(b"select set_config('cairn.read_orgs', %s, true)", ("{" + str(row[0]) + "}",))
            conn.execute(b"set local role cairn_scoped")
        for _ in range(calls):
            conn.execute(
                b"select vuln.vulnerabilities_json(null, null, false, null, null, 'all', %s, 50, 0)", (search,)
            )
    plans = [json.loads(n[n.index("{") :]) for n in notes if "item as materialized" in n]
    assert len(plans) == calls, notes

    def removed(node: dict[str, Any]) -> int:
        own = int(node.get("Rows Removed by Join Filter", 0))
        return own + sum(removed(child) for child in node.get("Plans", []))

    return [removed(p["Plan"]) for p in plans]


@pytest.mark.parametrize("scoped", [False, True], ids=["owner", "product_owner"])
@pytest.mark.parametrize("search", [None, "CVE-2099-10"], ids=["no_search", "search"])
def test_the_cve_list_keeps_its_plan_from_the_sixth_call_on(url: str, search: str | None, scoped: bool) -> None:
    # After five calls on one connection PostgreSQL may switch to a plan made without the values (a generic plan).
    # That plan compared every item with every exposure (480,000 rows here, 80 s at 50,000 items):
    # the function sets plan_cache_mode = force_custom_plan, as 0082 and 0087 do.
    rows = _join_filter_rows_per_call(url, search, scoped)
    assert max(rows) < LIMIT_JOIN_FILTER, (
        f"rows dropped by a join, call by call: {rows}; the plan changed after call 5: keep "
        "`set plan_cache_mode = force_custom_plan` on vuln.vulnerabilities_json and join the items by key"
    )


def test_the_big_functions_plan_every_call_with_its_values(url: str) -> None:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select p.proname from pg_proc p where p.pronamespace in ('vuln'::regnamespace, 'cmdb'::regnamespace) "
            b"and p.proname in ('vulnerabilities_json', 'ha_eval') "
            b"and not coalesce(p.proconfig, '{}') @> array['plan_cache_mode=force_custom_plan']"
        ).fetchall()
    assert not rows, f"{rows}: add `set plan_cache_mode = force_custom_plan` (a generic plan from call 6 took 80 s)"


def test_single_points_of_failure_do_not_read_a_step_again_for_each_row(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"set work_mem = '64kB'")
        conn.execute(b"set max_parallel_workers_per_gather = 0")
        sql = (
            b"select count(*) from cmdb.ha_eval((select array_agg(c.id) from cmdb.ci c "
            b"join cmdb.ci_class k on k.id = c.class_id where k.code = 'server'), false)"
        )
        row = conn.execute(b"explain (analyze, buffers, format json) " + sql).fetchone()
        assert row is not None
        plan: dict[str, Any] = row[0][0]["Plan"]
        read = int(plan.get("Temp Read Blocks", 0))
        assert read < LIMIT_TEMP_READ, f"{read} temporary pages read: a step is read again for each row; join it once"
        answer = conn.execute(sql).fetchone()
    assert answer is not None and answer[0] >= 500


def test_the_software_list_does_not_sort_every_line_of_software(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"set work_mem = '64kB'")
        conn.execute(b"set max_parallel_workers_per_gather = 0")
        sql = b"select vuln.packages_json(null, null, null, 10, 0)"
        row = conn.execute(b"explain (analyze, buffers, format json) " + sql).fetchone()
        assert row is not None
        plan: dict[str, Any] = row[0][0]["Plan"]
        read = int(plan.get("Temp Read Blocks", 0))
        assert read < LIMIT_SORT_READ, f"{read} temporary pages read: count the versions and items of the page only"
        page = conn.execute(sql).fetchone()
    assert page is not None
    assert page[0]["total"] == 200 and len(page[0]["items"]) == 10
    assert page[0]["items"][0]["items"] >= 1
