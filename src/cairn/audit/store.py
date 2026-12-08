"""SQL access of the audit module (schema `audit`, migration 0012): named statements and a small runner.

The runner works with a connection pool and a `Telemetry`, not with an HTTP request, because the background writer
and the retention job use it too. Every statement gets a span, a duration metric and a log line labelled with its
name (never SQL or values).
"""

import logging
import time
from collections.abc import Mapping

import psycopg
from opentelemetry.trace import Status, StatusCode
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from cairn.telemetry import LOGGER_NAME, Telemetry

log = logging.getLogger(f"{LOGGER_NAME}.db")


def json_param(value: object) -> Jsonb:
    """A JSON value as a query parameter."""
    return Jsonb(value)


class Db:
    """Runs one named statement in its own transaction on a pooled connection."""

    def __init__(self, pool: AsyncConnectionPool, telemetry: Telemetry, *, timeout: float = 5.0) -> None:
        self.pool = pool
        self._timeout = timeout
        self._tracer = telemetry.tracer_provider.get_tracer("cairn.db")
        self._duration = telemetry.meter_provider.get_meter("cairn.db").create_histogram(
            "db.client.operation.duration", unit="s", description="Duration of PostgreSQL statements"
        )

    async def fetch(self, name: str, sql: str, params: Mapping[str, object] | None = None) -> object | None:
        """Run `sql` (named placeholders) and return the first column of the first row, or None."""
        start = time.perf_counter()
        with self._tracer.start_as_current_span(f"postgresql {name}") as span:
            span.set_attribute("db.system.name", "postgresql")
            span.set_attribute("db.operation.name", name)
            try:
                async with self.pool.connection(timeout=self._timeout) as conn, conn.transaction():
                    cur = await conn.execute(sql.encode(), params)
                    row = await cur.fetchone()
            except psycopg.Error as exc:
                span.set_status(Status(StatusCode.ERROR))
                span.set_attribute("error.type", type(exc).__name__)
                raise
            finally:
                elapsed = time.perf_counter() - start
                self._duration.record(elapsed, {"db.system.name": "postgresql", "db.operation.name": name})
                log.info("sql executed", extra={"db_operation": name, "duration_s": elapsed})
        return None if row is None else row[0]


# A batch of calls, as a JSON array of objects with the keys of `ApiCall` in `cairn.audit.log`. Returns how many
# rows were written.
INSERT_CALLS = """
with new as (
    insert into audit.api_call (at, method, route, path_params, status, actor, actor_subject, roles, origin,
                                client_id, request_id, trace_id, duration_ms, change_set_id)
    select r.at, r.method, r.route, coalesce(r.path_params, '{}'::jsonb), r.status, r.actor, r.actor_subject,
           coalesce(r.roles, '{}'::text[]), r.origin, r.client_id, r.request_id, r.trace_id, r.duration_ms,
           r.change_set_id
    from jsonb_to_recordset(%(calls)s::jsonb) as r(
        at timestamptz, method text, route text, path_params jsonb, status smallint, actor text, actor_subject text,
        roles text[], origin text, client_id text, request_id uuid, trace_id text, duration_ms integer,
        change_set_id bigint)
    returning 1)
select count(*) from new
"""

# A page of calls, newest first, with filters. One row more than `limit` is read to tell whether older ones exist.
LIST_CALLS = """
with hit as (
    select c.*
    from audit.api_call c
    where (%(actor)s::text is null or c.actor = %(actor)s::text)
      and (%(statuses)s::int[] is null or c.status = any (%(statuses)s::int[]))
      and (%(route)s::text is null or c.route = %(route)s::text)
      and (%(since)s::timestamptz is null or c.at >= %(since)s::timestamptz)
      and (%(until)s::timestamptz is null or c.at < %(until)s::timestamptz)
    order by c.at desc, c.id desc
    limit %(limit)s::int + 1 offset %(offset)s::int),
page as (select * from hit order by at desc, id desc limit %(limit)s::int)
select jsonb_build_object(
    'limit', %(limit)s::int, 'offset', %(offset)s::int,
    'more', (select count(*) from hit) > %(limit)s::int,
    'items', (select coalesce(jsonb_agg(jsonb_build_object(
        'id', p.id, 'at', p.at, 'method', p.method, 'route', p.route, 'path_params', p.path_params,
        'status', p.status, 'actor', p.actor, 'actor_subject', p.actor_subject, 'roles', to_jsonb(p.roles),
        'origin', p.origin, 'client_id', p.client_id, 'request_id', p.request_id, 'trace_id', p.trace_id,
        'duration_ms', p.duration_ms, 'change_set_id', p.change_set_id)
        order by p.at desc, p.id desc), '[]'::jsonb) from page p))
"""

# Retention: delete the calls older than `days`. Returns `{"deleted": n}`.
CLEANUP_CALLS = """
with gone as (
    delete from audit.api_call where at < now() - make_interval(days => %(days)s::int)
    returning 1)
select jsonb_build_object('deleted', count(*)) from gone
"""
