"""Phase 7, step 6: 10,000 events and 20 triggers are matched in one pass (migration 0084, ADR 0072).

On the demo seed, one change set inserts 10,000 applications in four organizations (a third of them of high
criticality). Twenty triggers listen: by organization (with its subtree), by class, by origin, and eight with a
condition (criticality is high). One pass of the collector (`notify.collect`, as the job runs it) makes the 10,000
events and every delivery:

- within the limit of the scale group (30 seconds, about 3 times what a developer machine measures);
- each delivery holds at most 100 events of one trigger and one organization, and the triggers with a condition get
  only the items of high criticality;
- the statements of `notify.match`, read by auto_explain inside the function, are cheap enough that JIT never starts,
  and the statement of a condition reads the items by their primary key, never the whole table.

Set CAIRN_NOTIFY_MATCH to a file name to keep the times.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("psycopg",):
        pytest.importorskip(_module)

import psycopg
from psycopg.types.json import Jsonb

from cairn import demo, migrate

pytestmark = pytest.mark.xdist_group("scale")

MATCH_S = 30.0  # the limit of the scale group (tests/test_notify_events_scale.py): about 3 times a developer machine
EVENTS = 10_000
HIGH = {"field": "criticality", "op": "eq", "value": "high"}


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[tuple[str, list[str]]]:
    name = f"notify_match_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    demo.load(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"update cmdb.change_set set events_pending = false")
        orgs = [
            str(r[0])
            for r in conn.execute(
                b"select o.id from party.organization_info o where not exists (select 1 from party.organization_info x "
                b"where x.parent_id = o.id) order by o.name limit 4"
            )
        ]
        assert len(orgs) == 4
        conn.execute(b"select cmdb.begin_change('scale-setup', 'twenty triggers')")
        conn.execute(
            b"insert into notify.webhook (code, name, url, secret_name, created_by, updated_by) "
            b"values ('scale', 'Scale', 'https://hooks.example/scale', 'scale-secret', '', '')"
        )
        for i in range(20):
            kind = i % 5
            conn.execute(
                b"insert into notify.trigger (code, name, event_types, origins, org_id, class_code, condition, "
                b"webhook_id, created_by, updated_by, change_set_id) "
                b"select %s, %s, %s, %s, %s, %s, %s, w.id, '', '', 0 from notify.webhook w where w.code = 'scale'",
                (
                    f"scale-{i}",
                    f"Scale {i}",
                    ["ci.created", "ci.updated"] if i % 2 else ["ci.created"],
                    ["api", "ui"] if kind != 4 else ["sync"],
                    orgs[i % 4] if kind in (0, 1) else None,
                    "application" if kind in (1, 2) else None,
                    Jsonb(HIGH) if i % 5 in (0, 2) else None,
                ),
            )
        conn.execute(b"update cmdb.change_set set events_pending = false where id = cmdb.current_change_set()")
        conn.execute(b"select cmdb.begin_change('olga', 'ten thousand items', null, null, 'api')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id, criticality) "
            b"select k.id, 'scale-app-' || n, 'active', (%s::uuid[])[1 + n %% 4], "
            b"case when n %% 3 = 0 then 'high' else 'low' end "
            b"from cmdb.ci_class k cross join generate_series(1, %s) n where k.code = 'application'",
            (orgs, EVENTS),
        )
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
    yield url, orgs


def _plans(diag: psycopg.errors.Diagnostic, into: list[dict[str, Any]]) -> None:
    text = diag.message_primary or ""
    if "plan:" in text:
        into.append(json.loads(text.split("plan:", 1)[1]))


def _nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def test_ten_thousand_events_and_twenty_triggers_are_matched_in_one_pass(estate: tuple[str, list[str]]) -> None:
    url, orgs = estate
    plans: list[dict[str, Any]] = []
    with psycopg.connect(url) as conn:
        jit_above_cost = conn.execute(b"select current_setting('jit_above_cost')::float").fetchone()
        assert jit_above_cost is not None
        conn.add_notice_handler(lambda diag: _plans(diag, plans))
        conn.execute(b"load 'auto_explain'")
        conn.execute(b"set local auto_explain.log_min_duration = 0")
        conn.execute(b"set local auto_explain.log_nested_statements = on")
        conn.execute(b"set local auto_explain.log_format = json")
        conn.execute(b"set local client_min_messages = log")
        start = time.perf_counter()
        row = conn.execute(b"select notify.collect(100)").fetchone()
        took = time.perf_counter() - start
        conn.execute(b"reset client_min_messages")
        assert row is not None
        done = row[0]
        conn.commit()
        per_trigger = dict(
            conn.execute(
                b"select t.code, coalesce(sum(cardinality(d.event_ids)), 0)::int from notify.trigger t "
                b"left join notify.delivery d on d.trigger_id = t.id group by t.code"
            ).fetchall()
        )
        biggest = conn.execute(b"select max(cardinality(event_ids)) from notify.delivery").fetchone()
        mixed = conn.execute(
            b"select count(*) from notify.delivery d where (select count(distinct e.org_id) from notify.event e "
            b"where e.id = any (d.event_ids)) <> 1"
        ).fetchone()
        low = conn.execute(
            b"select count(*) from notify.delivery d join notify.trigger t on t.id = d.trigger_id "
            b"cross join unnest(d.event_ids) x(id) join notify.event e on e.id = x.id "
            b"join cmdb.ci c on c.id = e.ci_id where t.condition is not null and c.criticality <> 'high'"
        ).fetchone()
        org_high = conn.execute(
            b"select count(*)::int from cmdb.ci c where c.name like 'scale-app-%%' and c.org_id = %s "
            b"and c.criticality = 'high'",
            (orgs[0],),
        ).fetchone()
    report = (
        f"-- one pass: {took:.2f} s for {done['events']} events and 20 triggers; deliveries per trigger: {per_trigger}"
    )
    out = os.environ.get("CAIRN_NOTIFY_MATCH")
    if out:
        Path(out).write_text(report + "\n", encoding="utf-8")
    print(report)
    assert done["events"] == EVENTS, done
    assert took < MATCH_S, report
    assert biggest == (100,) and mixed == (0,) and low == (0,)
    high = EVENTS // 3
    assert per_trigger["scale-1"] == EVENTS // 4  # one organization, every application
    assert per_trigger["scale-2"] == high  # every organization, high only
    assert per_trigger["scale-3"] == EVENTS  # every organization, every class
    assert per_trigger["scale-4"] == 0  # sync only
    # One organization, high only: the items of the seed above (n % 4 == 0 and n % 3 == 0), read from the data.
    assert org_high is not None and org_high[0] == len([n for n in range(1, EVENTS + 1) if n % 12 == 0])
    assert per_trigger["scale-0"] == org_high[0]
    # The statements inside notify.match: under jit_above_cost, and a condition reads the items by their key.
    matched = [
        p for p in plans if "notify.trigger" in p.get("Query Text", "") or "trigger x" in p.get("Query Text", "")
    ]
    conditions = [p for p in plans if "x.id = any ($3)" in p.get("Query Text", "")]
    assert matched and conditions, [p.get("Query Text", "")[:80] for p in plans]
    for plan in matched + conditions:
        assert plan["Plan"]["Total Cost"] < jit_above_cost[0], (plan["Query Text"][:200], plan["Plan"]["Total Cost"])
    for plan in conditions:
        scans = [(n["Node Type"], n.get("Relation Name")) for n in _nodes(plan["Plan"])]
        assert ("Seq Scan", "ci") not in scans, plan
