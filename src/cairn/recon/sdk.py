"""The connector toolkit of Cairn (roadmap 4.5, ADR 0035): write a connector, send its records to Cairn.

Standard library only: a connector script that runs outside Cairn needs this file and Python, nothing else.

- `Record`: one record of a source (`type`, `key`, `payload`, `links`).
- `Connector`: what a connector author writes. A `name`, the record types it sends in full (`record_types`), a
  default `mapping` (rows as `PUT /sources/{code}/mapping` takes them), and `collect(config)`, which yields records.
- `Sink`: where the records go. `HttpSink` uses the push API with a bearer token, for a script outside Cairn.
  `cairn.recon.collect.DbSink` calls the same SQL functions from the worker (no HTTP, no token).
- `run_connector(connector, sink, config)`: open a run, send the records in batches of 5,000, count them, complete the
  run; on any error, abort the run. It never logs a payload: only counts.
- `dry_run` and `ListConnector`: run a connector (or a list of records) in mode `review` and read the plan.
- `read_secret(name)`: a secret by its name, from the environment or a mounted file.
- `NoRedirect`: a urllib handler that follows no redirect, for a connector that sends a token over HTTP.

See docs/connectors.md.
"""

import contextlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

log = logging.getLogger("cairn.recon.sdk")

BATCH = 5000  # records per call of `send`: the most the push API takes
MAX_BATCH_BYTES = 8 * 1024 * 1024  # a call stays under the 10 MB the push API takes
MAX_KEY = 500
_TYPE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_SECRET_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}$")
SECRETS_DIR = "/var/run/secrets/cairn"

# One call of the API: method, path and JSON body in; status and decoded JSON answer out.
Send = Callable[[str, str, object], tuple[int, object]]


class SinkError(Exception):
    """Cairn refused a call: the message says which call and why (Cairn's own words, which name nothing hidden)."""


class ConnectorError(ValueError):
    """A connector gave a record Cairn cannot take (a bad type or key, the same key twice)."""


@dataclass(frozen=True)
class Record:
    """One record of a source. `type` is the record type (`vm`, `person`), `key` its id in the source (unique per
    type), `payload` its fields (JSON), `links` the records or items it points to (see docs/connectors.md)."""

    type: str
    key: str
    payload: Mapping[str, object]
    links: Sequence[Mapping[str, object]] = ()

    def as_json(self) -> dict[str, object]:
        """The record as the push API takes it."""
        return {
            "type": self.type,
            "key": self.key,
            "payload": dict(self.payload),
            "links": [dict(x) for x in self.links],
        }


@dataclass(frozen=True)
class Config:
    """What a connector gets: the code of its source, its settings (`source_config`), and its secret, read by name
    (never in the settings). The secret is not shown by `repr`."""

    source: str
    settings: Mapping[str, object] = field(default_factory=dict)
    secret: str | None = field(default=None, repr=False)


class Connector(Protocol):
    """A connector: it reads a system and yields records. It writes nothing to Cairn itself."""

    @property
    def name(self) -> str:
        """The name a connector source names (`source.connector`)."""
        ...

    @property
    def record_types(self) -> Sequence[str]:
        """The record types it sends in full on each run: a record of these types that stops coming is missing."""
        ...

    @property
    def mapping(self) -> Sequence[Mapping[str, object]]:
        """The default mapping rows, used when the source has none yet."""
        ...

    def collect(self, config: Config) -> Iterator[Record]:
        """Yield every record of the source."""
        ...


class Sink(Protocol):
    """Where the records of a run go: the push API (`HttpSink`) or the database (`DbSink`)."""

    def open(self, source: str, *, full: bool, record_types: Sequence[str], mode: str) -> int:
        """Open a run; returns its id."""
        ...

    def send(self, source: str, run_id: int, records: Sequence[Record], first: int) -> None:
        """Store a batch of records (`first` is the number of the first record in the run, from 1)."""
        ...

    def complete(self, source: str, run_id: int, counts: Mapping[str, int]) -> dict[str, object]:
        """Close the run with the counts by type; returns the run. Fails when the counts do not match."""
        ...

    def abort(self, source: str, run_id: int) -> None:
        """Give the run up: nothing of it is applied."""
        ...


@runtime_checkable
class PlanReader(Protocol):
    """A sink that can read a run and its plan (`dry_run`)."""

    def read_plan(self, source: str, run_id: int) -> Plan:
        """The run and, once planned, the items of its plan."""
        ...


@dataclass(frozen=True)
class Plan:
    """A run (as `GET /sync-runs` gives it) and the items of its plan (as `GET /sync-runs/items` gives them)."""

    run: dict[str, object]
    items: list[dict[str, object]]

    @property
    def state(self) -> str:
        return str(self.run.get("state"))

    def actions(self) -> dict[str, str]:
        """The planned action of each record, by key."""
        return {str(i.get("key")): str(i.get("action")) for i in self.items}


@dataclass(frozen=True)
class RunResult:
    """What `run_connector` did: the run as `complete` returned it, and the records sent by type."""

    run_id: int
    run: dict[str, object]
    counts: dict[str, int]

    @property
    def state(self) -> str:
        return str(self.run.get("state"))


def _check(record: Record, seen: set[tuple[str, str]]) -> None:
    if not isinstance(record, Record):
        raise ConnectorError(f"a connector yields Record objects, not {type(record).__name__}")
    if not _TYPE.match(record.type):
        raise ConnectorError(f"bad record type {record.type!r}: lower-case letters, digits and `_`")
    if not isinstance(record.key, str) or not 1 <= len(record.key) <= MAX_KEY:
        raise ConnectorError(f"a key of a record of type {record.type} is a text of 1 to {MAX_KEY} characters")
    if (record.type, record.key) in seen:
        # The key, not the payload: a key is the id of the record in the source.
        raise ConnectorError(f"the record {record.type} {record.key!r} comes twice")
    seen.add((record.type, record.key))


def run_connector(
    connector: Connector,
    sink: Sink,
    config: Config,
    *,
    full: bool | None = None,
    mode: str = "auto",
    batch: int = BATCH,
) -> RunResult:
    """Run `connector` once and send its records to `sink` as one run of the source `config.source`.

    The run is full (records of `connector.record_types` that stop coming are missing) unless `full` is False, or the
    connector sends no type in full. Records go in batches of `batch` (at most 5,000, and about 8 MB). The run is
    completed with the counts by type, so Cairn checks that every record arrived. On any error, of the connector or of
    Cairn, the run is aborted and the error raised again. Only counts are logged.
    """
    if not 1 <= batch <= BATCH:
        raise ValueError(f"a batch is 1 to {BATCH} records")
    types = list(connector.record_types)
    is_full = bool(types) if full is None else full
    run_id = sink.open(config.source, full=is_full, record_types=types, mode=mode)
    counts: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    sent = 0
    try:
        chunk: list[Record] = []
        size = 0
        for record in connector.collect(config):
            _check(record, seen)
            chunk.append(record)
            size += len(json.dumps(record.as_json(), separators=(",", ":"), default=str))
            counts[record.type] = counts.get(record.type, 0) + 1
            if len(chunk) >= batch or size >= MAX_BATCH_BYTES:
                sink.send(config.source, run_id, chunk, sent + 1)
                sent += len(chunk)
                chunk, size = [], 0
        if chunk:
            sink.send(config.source, run_id, chunk, sent + 1)
            sent += len(chunk)
        run = sink.complete(config.source, run_id, counts)
    except Exception as exc:
        # Nothing of a run that is not complete is applied; abort it so the next run can start (the abort may fail
        # too, for example when Cairn stopped answering: the first error is the one raised).
        log.warning(
            "connector run aborted",
            extra={"source": config.source, "run_id": run_id, "records": sent, "error_type": type(exc).__name__},
        )
        with contextlib.suppress(Exception):
            sink.abort(config.source, run_id)
        raise
    log.info("connector run sent", extra={"source": config.source, "run_id": run_id, "records": sent})
    return RunResult(run_id=run_id, run=run, counts=counts)


# --- Over HTTP: the push API ---------------------------------------------------------------------------------------


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not followed: urllib would send the token to the new address, and a POST as a GET."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def http_sender(url: str, token: str | None, change: Mapping[str, str], timeout: float = 120) -> Send:
    """Calls of the API at `url` (http or https) with urllib: JSON in and out, the token and the change headers on each
    call. Redirects are not followed: the token goes only to the address given."""
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("the address of Cairn is an http or https address")
    base = url.rstrip("/")
    opener = urllib.request.build_opener(NoRedirect())
    head = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        head["Authorization"] = f"Bearer {token}"
    head |= {k: urllib.parse.quote(v, safe=" ") for k, v in change.items() if v}

    def send(method: str, path: str, body: object) -> tuple[int, object]:
        data = None if method == "GET" else json.dumps(body).encode()
        request = urllib.request.Request(  # noqa: S310 (an address the person gives, http or https only)
            base + path, data=data, method=method, headers=head
        )
        try:
            with opener.open(request, timeout=timeout) as reply:
                return reply.status, json.loads(reply.read() or b"null")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, {"detail": raw.decode(errors="replace")[:500]}

    return send


def _detail(answer: object) -> str:
    if isinstance(answer, dict) and "detail" in answer:
        return json.dumps(answer["detail"]) if not isinstance(answer["detail"], str) else answer["detail"]
    return json.dumps(answer)[:500]


def call(send: Send, what: str, method: str, path: str, body: object, expect: int = 200) -> dict[str, object]:
    """One call of the API; a SinkError (`<what>: Cairn answered <status>: <detail>`) unless it answers `expect`."""
    status, answer = send(method, path, body)
    if status != expect or not isinstance(answer, dict):
        raise SinkError(f"{what}: Cairn answered {status}: {_detail(answer)}")
    return answer


class HttpSink:
    """The push API of Cairn, with a bearer token (sign-in on) or none (sign-in off).

    `HttpSink.connect(url, token)` for a script; `HttpSink(send)` with any `Send` function (tests). The token is only in
    the `Authorization` header of each call: never in a log, a message or `repr`.
    """

    def __init__(self, send: Send) -> None:
        self._send = send

    @classmethod
    def connect(
        cls, url: str, token: str | None = None, change: Mapping[str, str] | None = None, timeout: float = 120
    ) -> HttpSink:
        """A sink for the API at `url`. `change` holds the headers `X-Actor`, `X-Change-Reason` and `X-Change-Ticket`
        (used when sign-in is off)."""
        return cls(http_sender(url, token, change or {}, timeout))

    def __repr__(self) -> str:
        return "HttpSink()"

    @staticmethod
    def _runs(source: str) -> str:
        return f"/sources/{urllib.parse.quote(source, safe='')}/runs"

    def open(self, source: str, *, full: bool, record_types: Sequence[str], mode: str) -> int:
        body = {"full": full, "record_types": list(record_types), "mode": mode}
        opened = call(self._send, "open a run", "POST", self._runs(source), body, 201)
        run_id = opened.get("id")
        if not isinstance(run_id, int):
            raise SinkError("open a run: Cairn gave no run id")
        return run_id

    def send(self, source: str, run_id: int, records: Sequence[Record], first: int) -> None:
        call(self._send, f"send records {first} to {first + len(records) - 1}", "POST",
             f"{self._runs(source)}/{run_id}/records", {"records": [r.as_json() for r in records]})  # fmt: skip

    def complete(self, source: str, run_id: int, counts: Mapping[str, int]) -> dict[str, object]:
        path = f"{self._runs(source)}/{run_id}/complete"
        return call(self._send, "complete the run", "POST", path, {"counts": dict(counts)})

    def abort(self, source: str, run_id: int) -> None:
        self._send("POST", f"{self._runs(source)}/{run_id}/abort", {})

    def read_plan(self, source: str, run_id: int) -> Plan:
        del source
        page = call(self._send, "read the run", "GET", f"/sync-runs?run_id={run_id}", None)
        found = page.get("items")
        if not isinstance(found, list) or not found or not isinstance(found[0], dict):
            raise SinkError("read the run: Cairn does not show this run")
        items: list[dict[str, object]] = []
        offset = 0
        while True:
            part = call(self._send, "read the plan", "GET",
                        f"/sync-runs/items?run_id={run_id}&limit=500&offset={offset}", None)  # fmt: skip
            got = part.get("items")
            rows = [i for i in got if isinstance(i, dict)] if isinstance(got, list) else []
            items += rows
            if not part.get("more") or not rows:
                break
            offset += len(rows)
        return Plan(run=found[0], items=items)


# --- Trying a connector ----------------------------------------------------------------------------------------------


@dataclass
class ListConnector:
    """A connector that yields a list of records: to try a mapping, or a connector's output, without the system it
    reads."""

    records: Iterable[Record]
    record_types: Sequence[str] = ()
    mapping: Sequence[Mapping[str, object]] = ()
    name: str = "list"

    def collect(self, config: Config) -> Iterator[Record]:
        del config
        yield from self.records


def dry_run(
    connector: Connector,
    sink: Sink,
    config: Config,
    *,
    reader: PlanReader | None = None,
    wait: Callable[[], None] = lambda: time.sleep(1),
    timeout: float = 600,
) -> Plan:
    """Run `connector` in mode `review` and read the plan: the run stops at `planned` and writes nothing.

    `reader` reads the plan (by default the sink itself, when it can). `wait` is called between two reads while the
    worker plans the run (in a test: run the worker once). Approve or cancel the run after (`POST /sync-runs/approve`
    or `/sync-runs/cancel`): until then the source takes no other run.
    """
    reader = reader or (sink if isinstance(sink, PlanReader) else None)
    if reader is None:
        raise TypeError("this sink cannot read a plan: give a reader")
    done = run_connector(connector, sink, config, mode="review")
    deadline = time.monotonic() + timeout
    while True:
        plan = reader.read_plan(config.source, done.run_id)
        if plan.state not in ("open", "loaded", "matching"):
            return plan
        if time.monotonic() > deadline:
            raise TimeoutError(f"run {done.run_id} was not planned within {timeout:g} seconds")
        wait()


# --- Secrets ---------------------------------------------------------------------------------------------------------


def read_secret(name: str, environ: Mapping[str, str] | None = None, directory: str | None = None) -> str:
    """The secret `name` (the `secret_name` of a source): the variable `CAIRN_SECRET_<NAME>` (upper case, every other
    sign as `_`), else the file `<name>` in `CAIRN_SECRETS_DIR` (default /var/run/secrets/cairn, a mounted OpenShift
    Secret), without its last line end. A KeyError names the secret, never its value, when it is not set."""
    env = os.environ if environ is None else environ
    if not _SECRET_NAME.match(name):
        raise KeyError(f"bad secret name {name!r}")
    variable = "CAIRN_SECRET_" + re.sub(r"[^A-Z0-9]", "_", name.upper())
    value = env.get(variable)
    if value:
        return value
    path = Path(directory or env.get("CAIRN_SECRETS_DIR") or SECRETS_DIR) / name
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        raise KeyError(f"the secret {name} is not set: no variable {variable} and no file {path}") from None
    return text.removesuffix("\n").removesuffix("\r")
