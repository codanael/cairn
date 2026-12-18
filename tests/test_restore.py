"""A database restored from a dump works (backup needs, docs/sizing.md and the operator guide).

The source database is filled by the normal code (the migrations, then the demo estate), changed once so that it has
history, dumped with `pg_dump` and restored with `pg_restore` in an empty database. Cairn must then work on it.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import shutil
import subprocess
import time
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg
from psycopg import sql

from cairn import demo, migrate

# The database keeps one pooled copy of the demo estate for the whole file: tests below only read it, except the last.
pytestmark = pytest.mark.xdist_group("test_restore")


def _tool(postgres: Postgres, name: str) -> Path:
    found = shutil.which(name, path=str(postgres.bin_dir)) or shutil.which(name)
    if found:
        return Path(found)
    if in_project_image():
        pytest.fail(f"{name} is missing from the check image: add it to ci/Dockerfile (PostgreSQL client tools)")
    pytest.skip(f"{name} not found (set PG_BIN, or run make check)")


def _create(postgres: Postgres, name: str) -> str:
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    return f"{base}&dbname={name}"


def _scalar(url: str, sql: str) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode()).fetchone()
        assert row is not None
        return row[0]


# One row count per table of the cmdb schema, in a stable order.
COUNTS = """
select string_agg(c.relname || '=' || (xpath('/row/n/text()',
    query_to_xml(format('select count(*) as n from %I.%I', n.nspname, c.relname), false, true, '')))[1]::text,
    ',' order by c.relname)
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'cmdb' and c.relkind = 'r'
"""
HISTORY_OF_THE_CHANGED_ITEM = """
select string_agg(h.row_version || h.op, ',' order by h.row_version) from cmdb.ci_history h
join cmdb.ci c on c.id = h.ci_id where c.name = 'demo-esx-01'
"""


@pytest.fixture(scope="module")
def databases(postgres: Postgres, tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    """The source database and the restored one, both URLs."""
    pg_dump, pg_restore = _tool(postgres, "pg_dump"), _tool(postgres, "pg_restore")
    stamp = time.monotonic_ns()
    source = _create(postgres, f"restore_src_{stamp}")
    assert migrate.migrate(source)
    assert demo.load(source) > 0
    with psycopg.connect(source) as conn:  # a change after the load: the item gets a second version in its history
        conn.execute(b"select cmdb.begin_change('restore-test')")
        conn.execute(b"update cmdb.ci set criticality = 'high' where name = 'demo-esx-01'")
    dump = tmp_path_factory.mktemp("dump") / "cairn.dump"
    name = f"restore_dst_{stamp}"
    subprocess.run(
        [pg_dump, "-h", str(postgres.socket_dir), "-d", f"restore_src_{stamp}", "-Fc", "-f", str(dump)],
        check=True,
        capture_output=True,
    )
    restored = _create(postgres, name)
    subprocess.run(
        [pg_restore, "-h", str(postgres.socket_dir), "-d", name, "--exit-on-error", str(dump)],
        check=True,
        capture_output=True,
    )
    return source, restored


def test_the_restored_database_says_it_is_up_to_date(databases: tuple[str, str]) -> None:
    assert migrate.migrate(databases[1]) == []


def test_every_table_has_the_rows_of_the_source(databases: tuple[str, str]) -> None:
    source, restored = databases
    counts = _scalar(source, COUNTS)
    assert isinstance(counts, str)
    assert "ci=" in counts
    assert _scalar(restored, COUNTS) == counts


def test_the_history_came_with_the_data(databases: tuple[str, str]) -> None:
    source, restored = databases
    history = _scalar(restored, HISTORY_OF_THE_CHANGED_ITEM)
    assert history == _scalar(source, HISTORY_OF_THE_CHANGED_ITEM)
    assert isinstance(history, str)
    assert history.count(",") >= 1  # at least two versions


def test_constraints_and_triggers_still_refuse_bad_data(databases: tuple[str, str]) -> None:
    with psycopg.connect(databases[1]) as conn:
        with pytest.raises(psycopg.errors.DatabaseError, match="no change set"):  # the history trigger
            conn.execute(b"update cmdb.ci set criticality = 'low' where name = 'demo-esx-01'")
        conn.rollback()
        conn.execute(b"select cmdb.begin_change('restore-test')")
        with pytest.raises(psycopg.errors.CheckViolation):  # the table constraint
            conn.execute(b"update cmdb.ci set name = '' where name = 'demo-esx-01'")


def test_sequences_continue_after_the_highest_id(databases: tuple[str, str]) -> None:
    restored = databases[1]
    with psycopg.connect(restored) as conn:
        columns = conn.execute(
            b"select table_schema, table_name, column_name from information_schema.columns where is_identity = 'YES'"
        ).fetchall()
        assert columns
        for schema, table, column in columns:
            top = conn.execute(
                sql.SQL("select coalesce(max({}), 0) from {}.{}").format(
                    sql.Identifier(column), sql.Identifier(schema), sql.Identifier(table)
                )
            ).fetchone()
            last = conn.execute(
                b"select last_value from pg_sequences where schemaname = %s "
                b"and sequencename = (select split_part(pg_get_serial_sequence(%s, %s), '.', 2))",
                (schema, f'"{schema}"."{table}"', column),
            ).fetchone()
            assert top is not None and last is not None
            assert (last[0] or 0) >= top[0], f"{schema}.{table}.{column} would reuse an id"


def test_a_new_item_can_be_created_and_its_history_triggers_still_run(databases: tuple[str, str]) -> None:
    restored = databases[1]
    with psycopg.connect(restored) as conn:
        conn.execute(b"select cmdb.begin_change('restore-test')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name) "
            b"select id, 'restored-new-01' from cmdb.ci_class where code = 'server'"
        )
        conn.execute(b"update cmdb.ci set criticality = 'low' where name = 'restored-new-01'")
    versions = _scalar(
        restored,
        "select string_agg(h.row_version || h.op, ',' order by h.row_version) from cmdb.ci_history h "
        "join cmdb.ci c on c.id = h.ci_id where c.name = 'restored-new-01'",
    )
    assert versions == "1I,2U"
