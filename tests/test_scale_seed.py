"""Phase 9 step 2: the scale seed (`python -m cairn.demo --scale`), here at a small size.

The full size (50,000 items, 1,000,000 library versions and lines) is loaded by hand to measure (docs/sizing.md). These
tests load the same SQL with sizes about 100 times smaller and check the shape: sizes follow the parameters, the
libraries are shared, an upgrade run leaves unused versions behind, and the match finds exposures.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate

pytestmark = pytest.mark.xdist_group("scale")

SMALL = {
    "items": 1_500,
    "apps": 100,
    "packages": 2_000,
    "versions_per": 10,
    "list_items": 50,
    "cves": 1_000,
    "cves_estate": 300,
}


@pytest.fixture(scope="module")
def scale(postgres: Postgres) -> str:
    name = f"scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, scale=SMALL) >= 1_500
    return url


def _scalar(url: str, sql: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode()).fetchone()
        assert row is not None
        return int(row[0])


def test_the_estate_has_the_size_of_the_parameters(scale: str) -> None:
    total = _scalar(scale, "select count(*) from cmdb.ci where name like 'demo-big-%' and deleted_at is null")
    assert 1_500 <= total <= 2_000  # at this size at least 1,000 VMs are made
    assert _scalar(scale, "select count(*) from cmdb.ci where name like 'demo-big-app-%-prod'") == SMALL["apps"]
    # a product owner who sees few items, for the row-level security measures
    assert _scalar(scale, "select count(*) from party.party where keycloak_subject = 'demo-sub-po'") == 1


def test_libraries_and_lines_follow_the_parameters_and_are_shared(scale: str) -> None:
    assert _scalar(scale, "select count(*) from vuln.package_version") == SMALL["packages"] * SMALL["versions_per"]
    lists = _scalar(scale, "select count(*) from vuln.software_list where received_by = 'demo-data'")
    assert lists == SMALL["apps"]
    lines = _scalar(scale, "select count(*) from vuln.software_item")
    assert 0.8 * lists * SMALL["list_items"] <= lines <= lists * SMALL["list_items"]
    # many applications share the common libraries
    assert _scalar(scale, "select max(n) from (select count(*) n from vuln.software_item group by package_id) t") >= 20


def test_the_match_finds_exposures(scale: str) -> None:
    assert _scalar(scale, "select count(*) from vuln.exposure") >= 500
    assert _scalar(scale, "select count(*) from vuln.ci_reach") >= 50


def test_an_upgrade_run_moves_lines_to_newer_versions_and_keeps_their_number(scale: str) -> None:
    newest = (
        "select count(*) from vuln.software_item i join vuln.package_version v on v.id = i.package_version_id"
        " where v.version in ('1.8', '1.9')"
    )
    lines, before = _scalar(scale, "select count(*) from vuln.software_item"), _scalar(scale, newest)
    with psycopg.connect(scale) as conn:
        demo.upgrade_scale(conn, 50)
    assert _scalar(scale, newest) > before
    assert _scalar(scale, "select count(*) from vuln.software_item") == lines


def test_an_upgrade_run_refuses_a_database_with_a_real_item(scale: str) -> None:
    with psycopg.connect(scale) as conn:
        conn.execute("select cmdb.begin_change('test', 'a real CI')")
        conn.execute(
            "insert into cmdb.ci (class_id, name, lifecycle) "
            "select id, 'billing', 'active' from cmdb.ci_class where code = 'application'"
        )
        with pytest.raises(demo.RealDataError):  # the same transaction sees it; nothing is committed
            demo.upgrade_scale(conn, 50)
        conn.rollback()


def test_the_scale_seed_refuses_to_load_twice(scale: str) -> None:
    with pytest.raises(demo.AlreadyLoadedError, match="empty one"):
        demo.load(scale, scale=SMALL)
