"""A database restored from a dump works (backup needs, docs/sizing.md and the operator guide).

The source database is filled by the normal code (the migrations, then the demo estate), changed once so that it has
history, dumped with `pg_dump` and restored with `pg_restore` in an empty database. Cairn must then work on it.
"""

# ruff: noqa: E402, S608  (E402: imports after the guard for the project image; S608: the queries only hold a constant filter)

import hashlib
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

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


# What is compared between the source and the restored database, in every Cairn schema (all but pg_*, information_schema
# and public). One query per kind of object, one line per object, so a failure names the kind and the object.
CAIRN = "n.nspname not like 'pg\\_%' and n.nspname not in ('information_schema', 'public')"
KINDS = {
    "schemas": f"select concat_ws(' ', n.nspname, n.nspacl) from pg_namespace n where {CAIRN}",
    "tables, row level security and grants": f"""
        select concat_ws(' ', c.oid::regclass, c.relkind, c.relrowsecurity, c.relforcerowsecurity, c.relowner::regrole,
                         c.relacl)
        from pg_class c join pg_namespace n on n.oid = c.relnamespace where {CAIRN} and c.relkind <> 'i'""",
    "columns (types, generated, identity, defaults, grants)": f"""
        select concat_ws(' ', a.attrelid::regclass || '.' || a.attname, format_type(a.atttypid, a.atttypmod),
                         a.attnotnull, a.attgenerated, a.attidentity, pg_get_expr(d.adbin, d.adrelid), a.attacl)
        from pg_attribute a join pg_class c on c.oid = a.attrelid join pg_namespace n on n.oid = c.relnamespace
        left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
        where {CAIRN} and c.relkind in ('r', 'p', 'v', 'm') and a.attnum > 0 and not a.attisdropped""",
    "policies": """
        select concat_ws(' ', schemaname || '.' || tablename, policyname, permissive, roles, cmd, qual, with_check)
        from pg_policies""",
    # Without parentheses: a dump writes `a and b and c` as `(a and b) and c`, the same condition.
    "constraints": f"""
        select concat_ws(' ', k.conrelid::regclass, k.conname, translate(pg_get_constraintdef(k.oid), '()', ''))
        from pg_constraint k join pg_namespace n on n.oid = k.connamespace where {CAIRN}""",
    "triggers": f"""
        select concat_ws(' ', t.tgrelid::regclass, t.tgenabled, pg_get_triggerdef(t.oid))
        from pg_trigger t join pg_class c on c.oid = t.tgrelid join pg_namespace n on n.oid = c.relnamespace
        where {CAIRN} and not t.tgisinternal""",
    "indexes": f"select indexdef from pg_indexes i join pg_namespace n on n.nspname = i.schemaname where {CAIRN}",
    "functions": f"""
        select concat_ws(' ', p.oid::regprocedure, p.prosecdef, p.proowner::regrole, p.proacl, p.proconfig,
                         md5(pg_get_functiondef(p.oid)))
        from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where {CAIRN} and p.prokind in ('f', 'p')
          and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')""",
    "row counts": f"""
        select c.oid::regclass || '=' || (xpath('/row/n/text()',
            query_to_xml(format('select count(*) as n from %s', c.oid::regclass), false, true, '')))[1]::text
        from pg_class c join pg_namespace n on n.oid = c.relnamespace where {CAIRN} and c.relkind in ('r', 'p')""",
    "history": "select count(*) || ' ' || md5(string_agg(h::text, '|' order by ci_id, row_version)) "
    "from cmdb.ci_history h",
}
HISTORY_OF_THE_CHANGED_ITEM = """
select string_agg(h.row_version || h.op, ',' order by h.row_version) from cmdb.ci_history h
join cmdb.ci c on c.id = h.ci_id where c.name = 'demo-esx-01'
"""


def snapshot(url: str) -> dict[str, list[str]]:
    """Every kind of object of the Cairn schemas, one sorted line each."""
    with psycopg.connect(url) as conn:
        return {
            kind: sorted(str(r[0]) for r in conn.execute(query.encode()).fetchall()) for kind, query in KINDS.items()
        }


def _start_cluster(postgres: Postgres, root: Path) -> Postgres:
    """A second, empty PostgreSQL server, as a new host would have (it knows no role of the first one)."""
    data, sockets = root / "data", root / "sock"
    sockets.mkdir(parents=True)
    subprocess.run(
        [postgres.bin_dir / "initdb", "-D", str(data), "-A", "trust", "-E", "UTF8", "--no-sync"],
        check=True,
        capture_output=True,
    )
    options = (
        f"-c listen_addresses='' -c unix_socket_directories={sockets} -c fsync=off -c dynamic_shared_memory_type=mmap"
    )
    subprocess.run(
        [postgres.bin_dir / "pg_ctl", "-D", str(data), "-w", "-o", options, "-l", str(root / "log"), "start"],
        check=True,
        capture_output=True,
    )
    return Postgres(sockets, postgres.bin_dir)


@pytest.fixture(scope="module")
def databases(postgres: Postgres, tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    """The source database and the one restored in a second, fresh server, both URLs."""
    pg_dump, pg_restore = _tool(postgres, "pg_dump"), _tool(postgres, "pg_restore")
    stamp = time.monotonic_ns()
    source = _create(postgres, f"restore_src_{stamp}")
    assert migrate.migrate(source)
    assert demo.load(source) > 0
    with psycopg.connect(source) as conn:
        # A change after the load: the item gets a second version in its history. And one file, so there is a row in
        # the schema collab, with bytes in a second table.
        conn.execute(b"select cmdb.begin_change('restore-test')")
        conn.execute(b"update cmdb.ci set criticality = 'high' where name = 'demo-esx-01'")
        added = conn.execute(
            b"select collab.add_attachment(id, 'disk.bin', 'application/octet-stream', 'clean', %s, %s) "
            b"from cmdb.ci where name = 'demo-esx-01'",
            (hashlib.sha256(b"cairn").hexdigest(), b"cairn"),
        ).fetchone()
        assert added is not None and added[0]
    dump = tmp_path_factory.mktemp("dump") / "cairn.dump"
    subprocess.run(
        [pg_dump, "-h", str(postgres.socket_dir), "-d", f"restore_src_{stamp}", "-Fc", "-f", str(dump)],
        check=True,
        capture_output=True,
    )
    fresh = _start_cluster(postgres, tmp_path_factory.mktemp("pg2"))
    try:
        # The role comes first, as deploy/README.md says for a DBA: roles belong to the cluster, not to the dump.
        fresh.psql(
            "create role cairn_scoped nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;"
            " grant cairn_scoped to current_user with set true, inherit false"
        )
        name = f"restore_dst_{stamp}"
        restored = _create(fresh, name)
        subprocess.run(
            [pg_restore, "-h", str(fresh.socket_dir), "-d", name, "--exit-on-error", str(dump)],
            check=True,
            capture_output=True,
        )
        yield source, restored
    finally:
        subprocess.run(
            [postgres.bin_dir / "pg_ctl", "-D", str(fresh.socket_dir.parent / "data"), "-m", "immediate", "stop"],
            check=False,
            capture_output=True,
        )


def test_the_restored_database_says_it_is_up_to_date(databases: tuple[str, str]) -> None:
    assert migrate.migrate(databases[1]) == []


def test_nothing_of_the_schemas_is_lost_or_changed(databases: tuple[str, str]) -> None:
    source, restored = databases
    before, after = snapshot(source), snapshot(restored)
    for kind in KINDS:
        assert after[kind] == before[kind], kind
    # The comparison has something to compare (not the complete list: it must contain these).
    assert {"cmdb", "collab", "vuln"} <= {line.split()[0] for line in before["schemas"]}
    for kind in ("policies", "constraints", "triggers", "functions"):
        assert len(before[kind]) > 10, kind
    assert any(" r t " in line for line in before["tables, row level security and grants"])
    assert any("cairn_scoped=" in line for line in before["tables, row level security and grants"])
    assert any(
        " s " in line and "org_id" in line for line in before["columns (types, generated, identity, defaults, grants)"]
    )
    assert "collab.attachment_blob=1" in before["row counts"]
    assert int(before["history"][0].split()[0]) > 2


def test_the_history_came_with_the_data(databases: tuple[str, str]) -> None:
    source, restored = databases
    history = _scalar(restored, HISTORY_OF_THE_CHANGED_ITEM)
    assert history == _scalar(source, HISTORY_OF_THE_CHANGED_ITEM)
    assert isinstance(history, str)
    assert history.count(",") >= 1  # at least two versions


# What a restore could lose, how to lose it in a copy of the restored database, and the kind that must notice.
LOSSES = {
    "a policy": (
        "do $$ declare p pg_policies; begin select * into p from pg_policies where schemaname = 'cmdb' limit 1; "
        "execute format('drop policy %I on %I.%I', p.policyname, p.schemaname, p.tablename); end $$",
        "policies",
    ),
    "the row level security flag": (
        "alter table cmdb.ci disable row level security",
        "tables, row level security and grants",
    ),
    "the grants of cairn_scoped": (
        "revoke all on all tables in schema cmdb from cairn_scoped",
        "tables, row level security and grants",
    ),
    "a foreign key": (
        "do $$ declare k record; begin select conrelid::regclass t, conname n into k from pg_constraint "
        "where contype = 'f' and connamespace = 'cmdb'::regnamespace limit 1; "
        "execute format('alter table %s drop constraint %I', k.t, k.n); end $$",
        "constraints",
    ),
    "a trigger outside cmdb.ci": (
        "do $$ declare t record; begin select tgrelid::regclass r, tgname n into t from pg_trigger "
        "where not tgisinternal and tgrelid <> 'cmdb.ci'::regclass limit 1; "
        "execute format('drop trigger %I on %s', t.n, t.r); end $$",
        "triggers",
    ),
    "the generated column of the history": (
        "alter table cmdb.ci_history alter column org_id drop expression",
        "columns (types, generated, identity, defaults, grants)",
    ),
    "a function": (
        "do $$ declare f regprocedure; begin select p.oid::regprocedure into f from pg_proc p "
        "where pronamespace = 'cmdb'::regnamespace and prosecdef limit 1; "
        "execute 'alter function ' || f || ' security invoker'; end $$",
        "functions",
    ),
    "a history row of another item": (
        "set session_replication_role = replica; delete from cmdb.ci_history where (ci_id, row_version) = "
        "(select ci_id, row_version from cmdb.ci_history order by ci_id limit 1)",
        "history",
    ),
    "the rows outside the schema cmdb": (
        "set session_replication_role = replica; delete from collab.attachment_blob",
        "row counts",
    ),
}


@pytest.mark.parametrize("loss", LOSSES)
def test_the_comparison_notices(databases: tuple[str, str], loss: str) -> None:
    """Proof that the comparison is not blind: lose one thing in a copy of the restored database, and it differs."""
    source, restored = databases
    statement, kind = LOSSES[loss]
    name = f"restore_broken_{time.monotonic_ns()}"
    with psycopg.connect(make_conninfo(restored, dbname="postgres"), autocommit=True) as conn:
        conn.execute(f'create database "{name}" template "{conninfo_to_dict(restored)["dbname"]}"'.encode())
    broken = make_conninfo(restored, dbname=name)
    with psycopg.connect(broken) as conn:
        conn.execute(statement.encode())
    before, after = snapshot(source), snapshot(broken)
    assert kind in [k for k in KINDS if after[k] != before[k]]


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
