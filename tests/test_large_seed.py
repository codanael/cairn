"""Roadmap item 0.1: a large fictional estate (about 5,000 CIs) for query plan checks.

`python -m cairn.demo --large` loads `src/cairn/demo_large.sql`. These tests load it into a fresh database, check its
size and shape, and check that the heavy queries (impact, single points of failure) stay within a time limit on it.
The limits are wide on purpose: they catch a plan that goes wrong (a scan per row, a walk that does not end), not a
few percent of speed.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import contextlib
import io
import time
import uuid

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from cairn.cmdb import store
from plan_work import blocks

# Time limits, in milliseconds, for one statement on the large estate.
IMPACT_OF_A_HOST_MS = 1_000
IMPACT_OF_A_DATACENTER_MS = 15_000
SINGLE_POINTS_OF_FAILURE_MS = 60_000
# Pages read by cmdb.ha_eval with every host and datacenter (what the report asks): 2.02 million before migration 0089,
# 0.51 million after. The limit sits between the two. The whole report reads 3.35 million before and 1.83 million
# after, a smaller gap (the rest of the report is unchanged), so the function alone is what is guarded. Counts work.
HA_EVAL_BLOCKS = 1_000_000
HA_EVAL_OF_EVERY_HOST = b"""
select count(*) from cmdb.ha_eval((select array_agg(c.id) from cmdb.ci c where c.deleted_at is null
    and (cmdb.class_under(c.class_id, 'host') or cmdb.class_under(c.class_id, 'datacenter'))), false)"""

CLASSES = {
    "datacenter",
    "server",
    "virtual_machine",
    "vmware_cluster",
    "redhat_cluster",
    "windows_cluster",
    "openshift_workload",
    "database_instance",
    "application",
    "application_instance",
    "business_service",
    "software",
}

# Every relationship of the large estate, as names, sorted: the same on every load.
EDGES = """
select coalesce(string_agg(t.code || ' ' || s.name || ' ' || g.name, ',' order by t.code, s.name, g.name), '')
from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
join cmdb.ci s on s.id = r.source_ci_id join cmdb.ci g on g.id = r.target_ci_id
where r.deleted_at is null and s.name like 'demo-big-%'
"""


def _fresh_database(postgres: Postgres) -> str:
    name = f"seed_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture(scope="module")
def large(postgres: Postgres) -> str:
    """A fresh database with every migration, the small demo estate and the large one."""
    url = _fresh_database(postgres)
    assert demo.load(url, large=True) >= 5_000
    return url


def _scalar(url: str, sql: str, params: dict[str, object] | None = None) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _id(url: str, name: str) -> uuid.UUID:
    found = _scalar(url, "select id from cmdb.ci where name = %(name)s and deleted_at is null", {"name": name})
    assert isinstance(found, uuid.UUID), name
    return found


def _timed(url: str, sql: str, params: dict[str, object] | None = None, warm: bool = True) -> tuple[object, float]:
    """Run `sql` and return its result and its time in ms; with `warm`, a first run fills the cache."""
    with psycopg.connect(url) as conn:
        if warm:
            conn.execute(sql.encode(), params).fetchone()
        start = time.perf_counter()
        row = conn.execute(sql.encode(), params).fetchone()
        elapsed_ms = (time.perf_counter() - start) * 1000
    assert row is not None
    return row[0], elapsed_ms


# --- Size and shape -------------------------------------------------------------------------------------------------


def test_the_large_seed_holds_about_5000_cis_of_every_main_class(large: str) -> None:
    total = _scalar(large, "select count(*) from cmdb.ci where name like 'demo-big-%' and deleted_at is null")
    assert isinstance(total, int) and 5_000 <= total <= 6_000
    classes = _scalar(
        large,
        "select array_agg(distinct k.code) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
        "where c.name like 'demo-big-%'",
    )
    assert isinstance(classes, list) and set(classes) >= CLASSES
    assert _scalar(large, "select count(*) from cmdb.ci where name like 'demo-big-dc-%'") == 2
    # the small demo estate is still there, next to the large one
    assert _scalar(large, "select count(*) from cmdb.ci where name = 'demo-app-billing'") == 1


def test_the_large_seed_links_its_cis_with_every_relationship_type_it_needs(large: str) -> None:
    rels = _scalar(
        large,
        "select count(*) from cmdb.ci_rel r join cmdb.ci s on s.id = r.source_ci_id "
        "where r.deleted_at is null and s.name like 'demo-big-%'",
    )
    assert isinstance(rels, int) and rels >= 12_000
    types = _scalar(
        large,
        "select array_agg(distinct t.code) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
        "join cmdb.ci s on s.id = r.source_ci_id where s.name like 'demo-big-%'",
    )
    assert isinstance(types, list)
    assert {"located_in", "member_of", "runs_on", "depends_on", "contains"} <= set(types)
    # every host is in a datacenter, every VM runs on a server, every application has an instance
    unplaced = _scalar(
        large,
        "select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
        "where c.name like 'demo-big-%' and k.code in ('server', 'virtual_machine') and not exists ("
        "  select 1 from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id"
        "  where t.code = 'located_in' and r.source_ci_id = c.id and r.deleted_at is null)",
    )
    assert unplaced == 0
    lonely_vms = _scalar(
        large,
        "select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
        "where c.name like 'demo-big-%' and k.code = 'virtual_machine' and not exists ("
        "  select 1 from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id"
        "  where t.code = 'runs_on' and r.source_ci_id = c.id and r.deleted_at is null)",
    )
    assert lonely_vms == 0
    empty_apps = _scalar(
        large,
        "select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
        "where c.name like 'demo-big-%' and k.code = 'application' and not exists ("
        "  select 1 from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id"
        "  where t.code = 'contains' and r.source_ci_id = c.id and r.deleted_at is null)",
    )
    assert empty_apps == 0


def test_the_large_seed_mixes_high_availability_modes(large: str) -> None:
    modes = _scalar(
        large,
        "select array_agg(distinct coalesce(attrs ->> 'ha_mode', 'missing')) from cmdb.ci "
        "where name like 'demo-big-app-%-%' or name like 'demo-big-db-%'",
    )
    assert isinstance(modes, list)
    assert {"none", "active_active", "active_passive", "vm_restart", "cluster", "container_replicas", "missing"} <= set(
        modes
    )


def test_loading_again_adds_nothing(large: str) -> None:
    rels = _scalar(large, "select count(*) from cmdb.ci_rel where deleted_at is null")
    assert demo.load(large, large=True) == 0
    assert _scalar(large, "select count(*) from cmdb.ci_rel where deleted_at is null") == rels
    dupes = _scalar(large, "select count(*) from (select 1 from cmdb.ci group by class_id, name having count(*) > 1) d")
    assert dupes == 0


def test_the_large_seed_is_the_same_on_every_load(large: str, postgres: Postgres) -> None:
    other = _fresh_database(postgres)
    demo.load(other, large=True)
    assert _scalar(other, EDGES) == _scalar(large, EDGES)
    attrs = "select string_agg(name || attrs::text, ',' order by name) from cmdb.ci where name like 'demo-big-%'"
    assert _scalar(other, attrs) == _scalar(large, attrs)


def test_the_large_seed_is_never_a_migration() -> None:
    assert demo.LARGE_SQL.is_file()
    assert demo.LARGE_SQL.parent != migrate.MIGRATIONS_DIR
    for _, path in migrate.discover():
        text = path.read_text(encoding="utf-8")
        assert "demo-big-" not in text and "demo_large" not in text, path.name


def test_the_large_seed_is_refused_on_a_database_with_real_cis(postgres: Postgres) -> None:
    url = _fresh_database(postgres)
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute("select cmdb.begin_change('test', 'a real CI')")
        conn.execute(
            "insert into cmdb.ci (class_id, name, lifecycle) "
            "select id, 'billing', 'active' from cmdb.ci_class where code = 'application'"
        )
    with pytest.raises(demo.RealDataError):
        demo.load(url, large=True)
    assert _scalar(url, "select count(*) from cmdb.ci where name like 'demo-%'") == 0


def test_the_large_seed_is_not_loaded_without_the_option(postgres: Postgres) -> None:
    url = _fresh_database(postgres)
    demo.load(url)
    assert _scalar(url, "select count(*) from cmdb.ci where name like 'demo-big-%'") == 0
    assert _scalar(url, "select count(*) from cmdb.ci where name = 'demo-app-billing'") == 1


def test_the_command_offers_the_large_option() -> None:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit) as stop:
        demo.main(["--help"])
    assert stop.value.code == 0
    assert "--large" in out.getvalue()


# --- Heavy queries on the large estate ------------------------------------------------------------------------------


def test_impact_of_one_host_runs_within_the_time_limit(large: str) -> None:
    host = _id(large, "demo-big-srv-0001")  # an ESXi host: its VMs, their instances, applications and services
    result, elapsed_ms = _timed(large, store.IMPACT, {"id": [host], "max_depth": 10})
    assert isinstance(result, dict)
    impacted = {str(x["name"]) for x in result["impacted"]}
    assert "demo-big-vm-0001" in impacted
    assert elapsed_ms < IMPACT_OF_A_HOST_MS, elapsed_ms


def test_impact_of_a_datacenter_runs_within_the_time_limit(large: str) -> None:
    dc = _id(large, "demo-big-dc-1")  # the widest walk: half of the estate
    result, elapsed_ms = _timed(large, store.IMPACT, {"id": [dc], "max_depth": 10})
    assert isinstance(result, dict)
    assert len(result["impacted"]) >= 1_000
    assert elapsed_ms < IMPACT_OF_A_DATACENTER_MS, elapsed_ms


def test_single_points_of_failure_run_within_the_time_limit(large: str) -> None:
    result, elapsed_ms = _timed(large, store.SPOF, warm=False)  # one run: it is the slow one
    assert isinstance(result, list)
    found = {(str(x["ci"]["class"]), str(x["outcome"])) for x in result if str(x["ci"]["name"]).startswith("demo-big-")}
    assert {("application", "stops"), ("business_service", "stops"), ("application", "unknown")} <= found
    assert elapsed_ms < SINGLE_POINTS_OF_FAILURE_MS, elapsed_ms


def test_the_ha_evaluation_of_every_host_reads_few_pages(large: str) -> None:
    with psycopg.connect(large) as conn:
        read = blocks(conn, HA_EVAL_OF_EVERY_HOST)
    assert read < HA_EVAL_BLOCKS, read


def test_the_impact_counts_are_those_of_the_full_impact(large: str) -> None:
    dc = _id(large, "demo-big-dc-1")
    params = {"id": [dc], "max_depth": 10}
    full = _scalar(large, store.IMPACT, params)
    counts = _scalar(large, store.IMPACT_COUNTS, params)
    assert isinstance(full, dict)
    assert isinstance(counts, dict)
    by_class: dict[str, int] = {}
    for x in full["impacted"]:
        by_class[str(x["class"])] = by_class.get(str(x["class"]), 0) + 1
    assert counts["counts"] == by_class
    assert counts["hidden"] == full["hidden"]
    assert counts["impacted"] == []
    missing = uuid.uuid4()
    assert _scalar(large, store.IMPACT_COUNTS, {"id": [missing], "max_depth": 10}) is None
