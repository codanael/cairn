"""Phase 9, step 19: the walk of the links stays cheap at 50,000 items (migration 0092).

Each test counts work, not time (docs/testing.md). The seed has one server that 1,500 application instances run on,
each in one of 10 applications: the walk from the server reaches 1,500 items in one level.

- cmdb.impacted_by_set joined the table of flows (542 rows) by a nested loop for each item of a level, and again for
  the providers of each item: with 1,500 items per level that is over 400,000 pairs of classes tested and dropped.
  Now the flow of a (type, class, class) is one lookup: no join drops more than a few rows.
- cmdb.single_points_of_failure called the whole walk once per failed host (with paths and severities it did not
  read). Its answer must stay the same as the walk gives: the path goes from the item to the failed host.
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

LIMIT_JOIN_FILTER = 20_000
CALLS = 8

pytestmark = pytest.mark.xdist_group("faster_walk")


@pytest.fixture(scope="module")
def url(postgres: Postgres) -> Iterator[str]:
    name = f"faster_walk_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    db = f"{base}&dbname={name}"
    assert migrate.migrate(db)
    with psycopg.connect(db) as conn:
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs) "
            b"select k.id, k.code || '-' || i, 'active', "
            b"       case when k.code = 'application_instance' then '{\"ha_mode\": \"none\"}'::jsonb "
            b"            else '{}'::jsonb end "
            b"from cmdb.ci_class k cross join lateral generate_series(1, case k.code when 'server' then 1 "
            b"     when 'application_instance' then 1500 else 10 end) i "
            b"where k.code in ('server', 'application_instance', 'application')"
        )
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
            b"select t.id, w.id, h.id from cmdb.ci w cross join cmdb.ci h "
            b"cross join cmdb.rel_type t where t.code = 'runs_on' and w.name like 'application_instance-%' "
            b"and h.name = 'server-1' "
            b"union all "
            b"select t.id, a.id, w.id from cmdb.ci w join cmdb.ci a "
            b"on a.name = 'application-' || (substr(w.name, 22)::int % 10 + 1) "
            b"cross join cmdb.rel_type t where t.code = 'contains' and w.name like 'application_instance-%'"
        )
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute(b"analyze")
    yield db


def _join_filter_rows_per_call(url: str, statement: bytes, marker: str) -> list[int]:
    """Rows that the joins of each call test and drop, on one connection (auto_explain, counted)."""
    notes: list[str] = []
    with psycopg.connect(url) as conn:
        conn.add_notice_handler(lambda d: notes.append(d.message_primary or ""))
        conn.execute(b"load 'auto_explain'")
        for setting in (b"log_min_duration = 0", b"log_nested_statements = on", b"log_format = json",
                        b"log_analyze = on", b"log_timing = off", b"log_level = notice"):  # fmt: skip
            conn.execute(b"set auto_explain." + setting)
        for _ in range(CALLS):
            conn.execute(statement)
    plans = [json.loads(n[n.index("{") :]) for n in notes if marker in n]
    assert len(plans) == CALLS, len(plans)

    def removed(node: dict[str, Any]) -> int:
        own = int(node.get("Rows Removed by Join Filter", 0))
        return own + sum(removed(child) for child in node.get("Plans", []))

    return [removed(p["Plan"]) for p in plans]


def test_the_walk_does_not_join_the_flows_for_each_item(url: str) -> None:
    rows = _join_filter_rows_per_call(
        url,
        b"select count(*) from cmdb.impacted_by_set(array[(select id from cmdb.ci where name = 'server-1')], 10)",
        "with recursive",
    )
    assert max(rows) < LIMIT_JOIN_FILTER, (
        f"rows dropped by a join, call by call: {rows}; read the flow of a (type, class, class) in the jsonb map "
        "`flow`, do not join the table of flows"
    )


def test_the_walk_finds_the_instances_and_the_applications(url: str) -> None:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select count(*) filter (where depth = 1), count(*) filter (where depth = 2), "
            b"count(*) filter (where cardinality(path) <> depth + 1) "
            b"from cmdb.impacted_by_set(array[(select id from cmdb.ci where name = 'server-1')], 10)"
        ).fetchone()
    assert rows == (1500, 10, 0)


def test_single_points_of_failure_give_the_path_from_the_item_to_the_host(url: str) -> None:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select s.ci_id, s.spof_id, s.outcome, s.path, a.name, h.name "
            b"from cmdb.single_points_of_failure() s join cmdb.ci a on a.id = s.ci_id "
            b"left join cmdb.ci h on h.id = s.spof_id where a.name like 'application-%'"
        ).fetchall()
        paths = conn.execute(
            b"select p.path from cmdb.impacted_by_set(array[(select id from cmdb.ci where name = 'server-1')], 50) p "
            b"join cmdb.ci a on a.id = p.ci_id where a.name = 'application-1'"
        ).fetchall()
    assert len(rows) == 10 and {r[2] for r in rows} == {"stops"} and {r[5] for r in rows} == {"server-1"}
    mine = next(r for r in rows if r[4] == "application-1")
    # The report reads the path of the walk backwards: from the item to the failed host.
    assert paths and list(reversed(paths[0][0])) == mine[3] and mine[3][0] == mine[0] and mine[3][-1] == mine[1]
