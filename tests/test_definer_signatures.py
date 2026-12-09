"""The SECURITY DEFINER functions of Cairn, with their arguments (ADR 0017, ADR 0022).

A definer function runs as the owner of the tables and sees every row. tests/test_tenancy_rls.py keeps the list of
their names; this file also pins their identity arguments (`pg_get_function_identity_arguments`), so that a new
argument (a new way to call a reviewed function) or a new overload is a reviewed change too, and checks that each one
has the owner of the tables as its owner.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import migrate

# name -> identity arguments. Change an entry only after a security review of the function.
DEFINER_SIGNATURES = {
    ("cmdb.trg_ci_history", ""),
    ("cmdb.trg_ci_rel_history", ""),
    ("cmdb.trg_ci_delete_cascade", ""),
    ("cmdb.trg_ci_rel_validate", ""),
    ("cmdb.trg_ci_rel_symmetric", ""),
    ("cmdb.organization_in_use", "p_org uuid, p_live_only boolean"),
    ("cmdb.impacted_by_set_full", "p_cis uuid[], p_max_depth integer"),
    ("cmdb.depends_on_set_full", "p_cis uuid[], p_max_depth integer"),
    ("cmdb.ha_eval_full", "p_failed uuid[], p_joint boolean"),
    ("cmdb.single_points_of_failure_full", "p_max_depth integer"),
    ("party.trg_party_validate", ""),
    ("party.trg_team_member_validate", ""),
    ("party.trg_organization_owner", ""),
    ("party.trg_history", ""),
    ("party.parties_of_subject", "p_subject text"),
    ("rights.party_has_grants", "p_party uuid"),
    ("rights.organization_granted", "p_org uuid"),
}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"definers_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def test_every_definer_function_has_its_reviewed_arguments(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select n.nspname || '.' || p.proname, pg_get_function_identity_arguments(p.oid) from pg_proc p "
            b"join pg_namespace n on n.oid = p.pronamespace "
            b"where p.prosecdef and n.nspname not in ('pg_catalog', 'information_schema')"
        ).fetchall()
    assert len(rows) == len(DEFINER_SIGNATURES), "an overload of a definer function"
    assert set(rows) == DEFINER_SIGNATURES


def test_every_definer_function_belongs_to_the_owner_of_the_tables(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select n.nspname || '.' || p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where p.prosecdef and n.nspname not in ('pg_catalog', 'information_schema') "
            b"and p.proowner <> (select relowner from pg_class where oid = 'cmdb.ci'::regclass)"
        ).fetchall()
    assert rows == []
