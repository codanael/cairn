"""Phase 7, step 9: the events of notes stay cheap with many notes (migration 0087, ADR 0075).

The pass of the collector (`notify.collect`) calls `collab.events_of` on every pass, since mentions need no trigger.
On the demo seed with 100,000 notes (a tenth of them with a mention, built with generate_series), the statement of
`collab.events_of` for a new change set with one note with a mention, read by auto_explain inside the function, reads
the notes by the index note_change_set and costs less than jit_above_cost, so JIT never starts.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("psycopg",):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate

pytestmark = pytest.mark.xdist_group("scale")

NOTES = 100_000


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[str]:
    name = f"mentions_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    demo.load(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('scale-setup', 'many notes', null, null, 'api')")
        # Fast: without the checks of the trigger (this test is about reading the notes, not writing them). In two
        # change sets (numbers below zero, so none is the one of the test), as after two big imports of notes: the
        # worst case for a plan that does not know the change sets it reads.
        conn.execute(b"alter table collab.note disable trigger note_0_rules")
        conn.execute(
            b"insert into collab.note (ci_id, body, author, change_set_id) "
            b"select c.ids[1 + n %% cardinality(c.ids)], 'note ' || n, 'scale-setup', -(1 + n %% 2) "
            b"from (select array_agg(id order by id) as ids from cmdb.ci) c cross join generate_series(1, %s) n",
            (NOTES,),
        )
        conn.execute(b"alter table collab.note enable trigger note_0_rules")
        conn.execute(
            b"insert into collab.note_mention (note_id, person_id) "
            b"select n.id, p.id from (select id, row_number() over (order by id) as k from collab.note) n "
            b"cross join (select id from party.party where kind = 'person' order by id limit 1) p "
            b"where n.k % 10 = 0"
        )
        conn.execute(b"update cmdb.change_set set events_pending = false")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
    yield url


def _plans(diag: psycopg.errors.Diagnostic, into: list[dict[str, Any]]) -> None:
    """Keep the plans that auto_explain sends to the client (`duration: ... plan:` and the plan in JSON)."""
    text = diag.message_primary or ""
    if "plan:" in text:
        into.append(json.loads(text.split("plan:", 1)[1]))


def _nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def test_the_events_of_notes_read_only_the_notes_of_their_change_sets(estate: str) -> None:
    plans: list[dict[str, Any]] = []
    with psycopg.connect(estate) as conn:
        assert conn.execute(b"select count(*) from collab.note").fetchone() == (NOTES,)
        conn.add_notice_handler(lambda diag: _plans(diag, plans))
        jit_above_cost = conn.execute(b"select current_setting('jit_above_cost')::float").fetchone()
        assert jit_above_cost is not None
        conn.execute(b"select cmdb.begin_change('olga', 'one more note', null, null, 'api')")
        row = conn.execute(
            b"select (collab.add_note((select id from cmdb.ci order by name limit 1), 'for @' || p.username, 'x')) "
            b"->> 'id', cmdb.current_change_set() "
            b"from party.party p where p.kind = 'person' and p.username is not null order by p.id limit 1"
        ).fetchone()
        assert row is not None
        note_id, change_set = row
        conn.execute(b"load 'auto_explain'")
        conn.execute(b"set local auto_explain.log_min_duration = 0")
        conn.execute(b"set local auto_explain.log_nested_statements = on")
        conn.execute(b"set local auto_explain.log_format = json")
        conn.execute(b"set local client_min_messages = log")
        found = conn.execute(b"select type, data from collab.events_of(%s)", ([change_set],)).fetchall()
        conn.execute(b"reset client_min_messages")
        conn.rollback()
    assert len(found) == 1 and found[0][0] == "note.added", found
    assert found[0][1]["note_id"] == note_id and len(found[0][1]["mentions"]) == 1, found
    reads = [p for p in plans if any(n.get("Relation Name") == "note" for n in _nodes(p["Plan"]))]
    reads = [p for p in reads if "events_of" not in p.get("Query Text", "")]  # the statement inside, not the call
    assert reads, [p.get("Query Text", "")[:80] for p in plans]
    for plan in reads:
        nodes = list(_nodes(plan["Plan"]))
        assert ("Seq Scan", "note") not in [(n["Node Type"], n.get("Relation Name")) for n in nodes], plan
        assert any(n.get("Index Name") == "note_change_set" for n in nodes), plan
        assert plan["Plan"]["Total Cost"] < jit_above_cost[0], (plan.get("Query Text", "")[:200], plan["Plan"])
