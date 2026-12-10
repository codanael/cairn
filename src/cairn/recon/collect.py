"""Built-in connectors run in the worker (roadmap 4.5, ADR 0035): the sink `DbSink` and the registry of connectors.

The job `recon.collect` (cairn.recon.jobs) reads a connector source, finds its connector here by name, reads its
secret by name (`cairn.recon.sdk.read_secret`) and runs it with `DbSink`: the same SQL functions as the push API
(`recon.open_run`, `send_records`, `complete_run`, `abort_run`), each call in its own transaction opened as the source
(its subject and roles, a change set of origin `sync`), with no HTTP and no token. `complete_run` adds the job
`recon.run`, which plans and applies the run as for any source.
"""

import importlib
from collections.abc import Callable, Mapping, Sequence

import psycopg
from psycopg.types.json import Jsonb

from cairn.recon import store
from cairn.recon.sdk import Connector, Plan, Record, SinkError

# Run one statement in its own transaction, as the source: name (for telemetry), SQL, parameters; the first column of
# the first row back.
Call = Callable[[str, str, Mapping[str, object]], object]

# Modules whose import registers built-in connectors (`register_builtin`). A connector module adds itself here.
CONNECTOR_MODULES: tuple[str, ...] = ("cairn.recon.openshift", "cairn.recon.ldap", "cairn.recon.vcenter")

_BUILTIN: dict[str, Callable[[], Connector]] = {}
_CONNECTORS: dict[str, Callable[[], Connector]] = {}


def register_builtin(name: str, factory: Callable[[], Connector]) -> None:
    """Make the built-in connector `name` known to the worker (a module of `CONNECTOR_MODULES` calls it once, when it
    is imported). A connector registered with `register_connector` under the same name comes first."""
    _BUILTIN.setdefault(name, factory)


def register_connector(name: str, factory: Callable[[], Connector]) -> None:
    """Make the connector `name` (the `connector` of a source) known to the worker, before a built-in connector of the
    same name (tests). A name is registered once."""
    if name in _CONNECTORS:
        raise ValueError(f"connector {name!r} is already registered")
    _CONNECTORS[name] = factory


def unregister_connector(name: str) -> None:
    """Forget the connector `name` registered with `register_connector` (tests); a built-in connector stays."""
    _CONNECTORS.pop(name, None)


def find_connector(name: str) -> Connector | None:
    """A new instance of the connector `name`, or None when the worker has no such connector."""
    for module in CONNECTOR_MODULES:
        importlib.import_module(module)
    factory = _CONNECTORS.get(name) or _BUILTIN.get(name)
    return None if factory is None else factory()


class DbSink:
    """The push API without HTTP: the SQL functions of the push API, each call through `call` (a transaction opened as
    the source). A refusal of Cairn is a SinkError with Cairn's own message, as `HttpSink` gives."""

    def __init__(self, call: Call) -> None:
        self._call = call

    def _run(self, what: str, name: str, sql: str, params: Mapping[str, object]) -> dict[str, object]:
        try:
            row = self._call(name, sql, params)
        except psycopg.Error as exc:
            raise SinkError(f"{what}: {exc.diag.message_primary or type(exc).__name__}") from None
        if row is None:
            raise SinkError(f"{what}: the source or the run is unknown")
        if not isinstance(row, dict):
            raise SinkError(f"{what}: Cairn gave no run")
        return row

    def open(self, source: str, *, full: bool, record_types: Sequence[str], mode: str) -> int:
        params = {"code": source, "full": full, "record_types": list(record_types), "mode": mode}
        run_id = self._run("open a run", "recon open run", store.OPEN_RUN, params).get("id")
        if not isinstance(run_id, int):
            raise SinkError("open a run: Cairn gave no run id")
        return run_id

    def send(self, source: str, run_id: int, records: Sequence[Record], first: int) -> None:
        params = {"code": source, "run": run_id, "records": Jsonb([r.as_json() for r in records])}
        self._run(f"send records {first} to {first + len(records) - 1}", "recon send records", store.SEND_RECORDS,
                  params)  # fmt: skip

    def complete(self, source: str, run_id: int, counts: Mapping[str, int]) -> dict[str, object]:
        params = {"code": source, "run": run_id, "counts": Jsonb(dict(counts))}
        run = self._run("complete the run", "recon complete run", store.COMPLETE_RUN, params)
        if run.get("state") == "failed":
            raise SinkError(f"complete the run: {run.get('message') or 'the run failed'}")
        return run

    def abort(self, source: str, run_id: int) -> None:
        self._run("abort the run", "recon abort run", store.ABORT_RUN, {"code": source, "run": run_id})

    def read_plan(self, source: str, run_id: int) -> Plan:
        del source
        run = self._run("read the run", "recon run json", store.RUN_JSON, {"run": run_id})
        items: list[dict[str, object]] = []
        offset = 0
        while True:
            params = {"run": run_id, "action": None, "errors": False, "limit": 500, "offset": offset}
            page = self._run("read the plan", "recon run items", store.RUN_ITEMS, params)
            got = page.get("items")
            rows = [i for i in got if isinstance(i, dict)] if isinstance(got, list) else []
            items += rows
            if not page.get("more") or not rows:
                break
            offset += len(rows)
        return Plan(run=run, items=items)
