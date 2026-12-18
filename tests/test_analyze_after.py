"""Migration 0089: `jobs.analyze_after` refreshes table statistics after a large change, and only then."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate

TABLES = ["cmdb.ci", "vuln.exposure"]
LAST = b"select count(*) from pg_stat_user_tables where relname in ('ci', 'exposure') and last_analyze is not null"


@pytest.fixture(scope="module")
def url(postgres: Postgres) -> str:
    name = f"analyze_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    assert migrate.migrate(f"{base}&dbname={name}")
    return f"{base}&dbname={name}"


def test_a_small_change_analyzes_nothing_and_a_large_one_does(url: str) -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        assert conn.execute(b"select jobs.analyze_after(9999, %s::text[])", (TABLES,)).fetchone() == (False,)
        assert conn.execute(b"select jobs.analyze_after(10000, %s::text[])", (TABLES,)).fetchone() == (True,)
        conn.execute(b"select pg_stat_force_next_flush()")
        assert conn.execute(LAST).fetchone() == (2,)


def test_a_role_that_cannot_analyze_gets_false_and_the_statistics_do_not_change(url: str) -> None:
    # The role that is not the owner: analyze would only warn and skip, so nothing is done and the answer is false.
    last = b"select last_analyze from pg_stat_user_tables where relname = 'ci' and schemaname = 'cmdb'"
    with psycopg.connect(url, autocommit=True) as owner:
        owner.execute(b"select jobs.analyze_after(10000, %s::text[])", (TABLES,))
        owner.execute(b"select pg_stat_force_next_flush()")
        before = owner.execute(last).fetchone()
    assert before is not None and before[0] is not None
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"set role cairn_scoped")
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        assert conn.execute(b"select jobs.analyze_after(50000, %s::text[])", (TABLES,)).fetchone() == (False,)
    with psycopg.connect(url, autocommit=True) as owner:
        owner.execute(b"select pg_stat_force_next_flush()")
        assert owner.execute(last).fetchone() == before
