"""Phase 7, step 10: the nightly statement of an alert before a date stays cheap on the large seed (migration 0088).

On the demo seed with the large estate (about 5,000 more items), the two seeded alerts are turned on: "End of support"
on every item (a third of the product models end within 30 days) and "Licence end date". One night runs each alert
with one statement (`notify.date_alert_run`, read by auto_explain inside the function): its plan costs less than
jit_above_cost, so JIT never starts, and the second night writes nothing. The preview of the same alert reads a
few pages per item (tests/plan_work.py), and writes nothing. The night of one alert and one pass of the pump are also
counted in pages, per item.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("psycopg",):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from plan_work import blocks

pytestmark = pytest.mark.xdist_group("scale")


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[str]:
    name = f"date_alerts_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('scale-setup', 'dates near')")
        conn.execute(
            b"update catalog.product_model m set end_of_sale = null, end_of_extended_support = null, "
            b"end_of_support = current_date + (x.n % 90)::int "
            b"from (select id, row_number() over (order by id) as n from catalog.product_model) x where x.id = m.id"
        )
        conn.execute(b"update notify.date_alert set enabled = true where code in ('end-of-support', 'licence-end')")
        conn.execute(b"update cmdb.change_set set events_pending = false")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
    yield url


def _plans(diag: psycopg.errors.Diagnostic, into: list[dict[str, Any]]) -> None:
    text = diag.message_primary or ""
    if "plan:" in text:
        into.append(json.loads(text.split("plan:", 1)[1]))


def test_one_night_of_the_seeded_alerts_is_cheap_on_the_large_seed(estate: str) -> None:
    day = datetime.now(UTC).date()
    plans: list[dict[str, Any]] = []
    with psycopg.connect(estate) as conn:
        jit_above_cost = conn.execute(b"select current_setting('jit_above_cost')::float").fetchone()
        assert jit_above_cost is not None
        counted = conn.execute(b"select count(*) from cmdb.ci where deleted_at is null").fetchone()
        assert counted is not None
        items = int(counted[0])
        fires = conn.execute(
            b"select count(*) from cmdb.ci c where c.deleted_at is null "
            b"and cmdb.ci_end_of_support(c.product_model_id, c.os_model_id) between %s and %s",
            (day, day + timedelta(days=90)),
        ).fetchone()
        assert fires is not None and fires[0] > 100, fires
        run_pages = blocks(
            conn,
            b"select notify.date_alert_run(a.id, %s) from notify.date_alert a where a.code = 'end-of-support'",
            (day,),
        )
        conn.rollback()  # the pages of one night of one alert, counted on the real run; nothing stays
        conn.add_notice_handler(lambda diag: _plans(diag, plans))
        conn.execute(b"load 'auto_explain'")
        conn.execute(b"set local auto_explain.log_min_duration = 0")
        conn.execute(b"set local auto_explain.log_nested_statements = on")
        conn.execute(b"set local auto_explain.log_format = json")
        conn.execute(b"set local client_min_messages = log")
        first = conn.execute(
            b"select a.code, notify.date_alert_run(a.id, %s) from notify.date_alert a where a.enabled order by a.code",
            (day,),
        ).fetchall()
        conn.execute(b"reset client_min_messages")
        conn.commit()
        found = {code: answer for code, answer in first}
        assert found["end-of-support"]["needs_fix"] is False and found["end-of-support"]["items"] > 100, found
        assert found["licence-end"]["needs_fix"] is False, found
        second = conn.execute(
            b"select notify.date_alert_run(a.id, %s) from notify.date_alert a where a.code = 'end-of-support'", (day,)
        ).fetchone()
        assert second is not None and second[0]["items"] == 0
        events = conn.execute(b"select count(*) from notify.event where type = 'date.approaching' and pending")
        assert events.fetchone() == (sum(int(a["items"]) for a in found.values()),)
        pump_pages = blocks(conn, b"select notify.collect(100000)")
        conn.rollback()
        preview = blocks(
            conn,
            b"select notify.date_alert_preview(%s::jsonb, %s)",
            (json.dumps({"date_field": "end_of_support", "days_before": [90, 30, 7], "code": "end-of-support"}), day),
        )
        conn.rollback()
    runs = [p for p in plans if "date_alert_sent" in p.get("Query Text", "") and "with hit as" in p["Query Text"]]
    assert len(runs) == 2, [p.get("Query Text", "")[:80] for p in plans]
    for plan in runs:
        assert plan["Plan"]["Total Cost"] < jit_above_cost[0], (plan["Query Text"][:200], plan["Plan"]["Total Cost"])
    # The preview reads each item once, with its two product models and its sent thresholds by their keys: a few pages
    # per item (about 4 on this seed), never a walk of a table per item.
    assert preview < 10 * items, (preview, items)
    # One night of one alert reads each item through its keys and writes one row per threshold that fires: about ten
    # pages per item, never a walk of a table per item. One pass of the pump reads the events of the night once.
    assert run_pages < 30 * items  # measured: about 13 per item, (run_pages, items)
    assert pump_pages < 20 * items  # measured: about 7 per item, (pump_pages, items)
