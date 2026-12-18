"""Job kinds of the vuln module (ADR 0039, ADR 0042): `vuln.feed_import` imports the feeds from the mirror;
`vuln.check_feeds` notes the feeds with no successful import for a while; `vuln.match` matches the versions of the
estate with the feeds and opens and closes the exposures of items, then computes the business reach of the items newly
exposed; `vuln.reach` computes again the business reach of every exposed item (nightly, ADR 0043); `vuln.snapshot`
writes the daily counts of exposures.

`vuln.feed_import` (payload: `feed`, optional, the code of one feed; else every feed that is on) reads, for each feed,
the manifest of its folder in the mirror, asks the database which files it has not applied yet, and applies them in
the order of the manifest: each file is checked against its manifest (size and sha256), cut into documents, and sent in
batches (one transaction each) to the loader of its kind (`vuln.load_osv`, `vuln.load_nvd`, `vuln.load_redhat`,
`vuln.load_kev`, `vuln.load_epss`). The
file is then noted as applied, so a stopped import goes on from the next file. A document that cannot be read is
counted and reported, and the import goes on. A batch that the database refuses is sent again document by document:
the refused ones are counted as failed. When the mirror fails (cannot be reached, a file is not the one its manifest
names), the import of that feed fails with the message, and the other feeds go on.

The mirror is set by `CAIRN_VULN_MIRROR` (cairn.vuln.feeds.mirror_from_env); without it the job does nothing. The
worker runs these jobs as the owner: feeds are global data. Only counts are logged, never a document.
"""

import asyncio
import contextlib
import logging
import re
from collections.abc import Awaitable, Callable, Iterator, Mapping
from datetime import UTC, date, datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from cairn.jobs.api import JobContext, Payload, Result, register
from cairn.vuln import feeds, store

log = logging.getLogger("cairn.vuln.feeds")

_FEED = re.compile(r"^[a-z][a-z0-9-]{1,49}$")
_DEFAULT_HOURS = 48
# The business reach is computed in batches of this many items (one transaction each, about 20 ms of walk per item).
_REACH_BATCH = 200
_REACH_MAX_BATCHES = 10_000
# Errors of the data of one document (values, constraints, limits, our own CMD01 of a loader): the batch is sent
# again document by document. Other errors (the database is away, the import was taken over) end the job.
_DATA_CLASSES = ("22", "23", "54")

Fetch = Callable[[str, str, Mapping[str, object] | None], Awaitable[object | None]]


class _Started(BaseModel):
    state: str
    import_id: int | None = None
    kind: str | None = None
    path: str | None = None


def _data_error(exc: psycopg.Error) -> bool:
    return (exc.sqlstate or "").startswith(_DATA_CLASSES)


def _message(exc: psycopg.Error) -> str:
    return (exc.diag.message_primary or "the database refused the document")[:300]


async def _note(fetch: Fetch, import_id: int, bad: list[feeds.Bad]) -> None:
    """Count the documents that cannot be read; the import keeps the first ones with their reason."""
    if bad:
        await fetch("vuln note problems", store.NOTE_PROBLEMS,
                    {"import": import_id, "bad": Jsonb([b.as_json() for b in bad])})  # fmt: skip


# The loaders of the kinds of feeds whose files hold documents: the name of the statement and the statement.
_DOC_LOADERS = {
    "osv": ("vuln load osv", store.LOAD_OSV),
    "nvd": ("vuln load nvd", store.LOAD_NVD),
    "redhat": ("vuln load redhat", store.LOAD_REDHAT),
}


async def _load_docs(fetch: Fetch, kind: str, import_id: int, docs: list[dict[str, object]]) -> None:
    """One batch; when the database refuses its data, document by document."""
    if not docs:
        return
    name, sql = _DOC_LOADERS[kind]
    try:
        await fetch(name, sql, {"import": import_id, "docs": Jsonb(docs)})
        return
    except psycopg.Error as exc:
        if not _data_error(exc):
            raise
        if len(docs) == 1:
            await _note(fetch, import_id, [feeds.Bad(feeds.doc_key(docs[0]), _message(exc))])
            return
    for doc in docs:
        await _load_docs(fetch, kind, import_id, [doc])


async def _apply_osv(fetch: Fetch, import_id: int, name: str, data: bytes) -> None:
    for docs, bad in feeds.batches(feeds.osv_documents(name, data)):
        await _note(fetch, import_id, bad)
        await _load_docs(fetch, "osv", import_id, docs)


async def _apply_nvd(fetch: Fetch, import_id: int, name: str, data: bytes) -> None:
    for docs, bad in feeds.batches(feeds.nvd_documents(name, data)):
        await _note(fetch, import_id, bad)
        await _load_docs(fetch, "nvd", import_id, docs)


async def _apply_redhat(fetch: Fetch, import_id: int, name: str, data: bytes) -> None:
    for docs, bad in feeds.batches(feeds.redhat_documents(name, data)):
        await _note(fetch, import_id, bad)
        await _load_docs(fetch, "redhat", import_id, docs)


async def _apply_kev(fetch: Fetch, import_id: int, name: str, data: bytes) -> None:
    doc = feeds.kev_document(name, data)
    if isinstance(doc, feeds.Bad):
        await _note(fetch, import_id, [doc])
        return
    try:
        await fetch("vuln load kev", store.LOAD_KEV, {"import": import_id, "doc": Jsonb(doc)})
    except psycopg.Error as exc:
        if not _data_error(exc):
            raise
        await _note(fetch, import_id, [feeds.Bad(name, _message(exc))])


def _epss_batches(rows: Iterator[feeds.EpssRow | feeds.Bad]) -> Iterator[tuple[list[feeds.EpssRow], list[feeds.Bad]]]:
    batch: list[feeds.EpssRow] = []
    bad: list[feeds.Bad] = []
    for row in rows:
        if isinstance(row, feeds.Bad):
            bad.append(row)
            continue
        batch.append(row)
        if len(batch) >= feeds.EPSS_BATCH:
            yield batch, bad
            batch, bad = [], []
    if batch or bad:
        yield batch, bad


async def _apply_epss(fetch: Fetch, import_id: int, name: str, data: bytes, data_date: str | None) -> None:
    as_of, rows = feeds.epss_rows(name, data)
    if as_of is None:
        as_of = date.fromisoformat(data_date[:10]) if data_date else date.today()
    for batch, bad in _epss_batches(rows):
        await _note(fetch, import_id, bad)
        if batch:
            await fetch("vuln load epss", store.LOAD_EPSS, {
                "import": import_id, "as_of": as_of, "codes": [r.code for r in batch],
                "scores": [r.score for r in batch], "percentiles": [r.percentile for r in batch],
            })  # fmt: skip


async def import_feed(fetch: Fetch, mirror: feeds.Mirror, code: str, job_id: int | None) -> dict[str, object]:
    """Import feed `code` from `mirror`: the files of its manifest that are not applied yet. Returns the state and the
    counts of the import (or `{state}` when it did not start: `off`, `busy`, `unknown`)."""
    started = _Started.model_validate(await fetch("vuln start import", store.START_IMPORT,
                                                  {"feed": code, "job": job_id}))  # fmt: skip
    if started.state != "running" or started.import_id is None or not started.kind or not started.path:
        return {"state": started.state}
    import_id, kind, folder = started.import_id, started.kind, started.path
    error: str | None = None
    try:
        manifest = feeds.read_manifest(await asyncio.to_thread(mirror.get, folder, feeds.MANIFEST,
                                                               feeds.MAX_MANIFEST))  # fmt: skip
        listed = [{"path": f.path, "sha256": f.sha256} for f in manifest.files]
        todo = await fetch("vuln files to apply", store.FILES_TO_APPLY,
                           {"import": import_id, "data_date": manifest.data_date, "files": Jsonb(listed)})  # fmt: skip
        by_path = {f.path: f for f in manifest.files}
        for item in todo if isinstance(todo, list) else []:
            ref = by_path[str(item["path"])] if isinstance(item, dict) else None
            if ref is None:
                continue
            data = await asyncio.to_thread(feeds.fetch_file, mirror, folder, ref)
            if kind == "osv":
                await _apply_osv(fetch, import_id, ref.path, data)
            elif kind == "nvd":
                await _apply_nvd(fetch, import_id, ref.path, data)
            elif kind == "redhat":
                await _apply_redhat(fetch, import_id, ref.path, data)
            elif kind == "kev":
                await _apply_kev(fetch, import_id, ref.path, data)
            elif kind == "epss":
                await _apply_epss(fetch, import_id, ref.path, data, manifest.data_date)
            else:
                raise feeds.FeedError(f"Cairn cannot read feeds of the kind {kind}")
            await fetch("vuln file applied", store.FILE_APPLIED, {"import": import_id, "path": ref.path,
                                                                 "sha": ref.sha256})  # fmt: skip
    except feeds.FeedError as exc:
        error = str(exc)
        log.warning("feed import failed", extra={"feed": code, "import_id": import_id})
    except Exception as exc:
        # Anything else ends the job; the import is closed as failed (when the database still answers) instead of
        # staying `running` until the next import takes it over.
        with contextlib.suppress(Exception):
            await fetch("vuln finish import", store.FINISH_IMPORT,
                        {"import": import_id, "error": f"the import stopped: {type(exc).__name__}"})  # fmt: skip
        raise
    done = await fetch("vuln finish import", store.FINISH_IMPORT, {"import": import_id, "error": error})
    if not isinstance(done, dict):
        return {"state": "lost"}
    counts = {k: v for k, v in done.items() if k in ("new", "changed", "unchanged", "withdrawn", "failed",
                                                     "files_applied") and isinstance(v, int)}  # fmt: skip
    log.info("feed import ended", extra={"feed": code, "import_id": import_id, "state": done.get("state"), **counts})
    return {"state": str(done.get("state")), "import_id": import_id, **counts}


@register("vuln.feed_import")
async def feed_import(ctx: JobContext, payload: Payload) -> Result:
    """Import the feeds that are on (or the feed `feed` of the payload) from the mirror."""
    code = payload.get("feed")
    if code is not None and (not isinstance(code, str) or not _FEED.match(code)):
        raise ValueError("`feed` must be the code of a feed")
    mirror = feeds.mirror_from_env()
    if mirror is None:
        return {"mirror": "not set (CAIRN_VULN_MIRROR)"}
    if code is None:
        found = await ctx.fetch("vuln enabled feeds", store.ENABLED_FEEDS)
        codes = [c for c in found if isinstance(c, str)] if isinstance(found, list) else []
    else:
        codes = [code]
    results: dict[str, object] = {}
    for c in codes:
        results[c] = await import_feed(ctx.fetch, mirror, c, ctx.job_id)
    changed = sum(v for r in results.values() if isinstance(r, dict)
                  for k, v in r.items() if k in ("new", "changed", "withdrawn") and isinstance(v, int))  # fmt: skip
    await _analyze(ctx.fetch, changed, ["vuln.vulnerability", "vuln.affected", "vuln.affected_range"])
    return {"feeds": results}


@register("vuln.check_feeds")
async def check_feeds(ctx: JobContext, payload: Payload) -> Result:
    """Note the feeds that are on and had no successful import for `hours` (payload, default 48) hours (daily)."""
    hours = payload.get("hours", _DEFAULT_HOURS)
    if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= 8760:
        raise ValueError("`hours` must be a whole number from 1 to 8760")
    found = await ctx.fetch("vuln check feeds", store.CHECK_FEEDS, {"hours": hours})
    if not isinstance(found, dict):
        return {}
    if found.get("stale"):
        log.warning("vulnerability feeds without a recent import", extra={"feeds": found.get("feeds")})
    return dict(found)


@register("vuln.match")
async def match(ctx: JobContext, payload: Payload) -> Result:
    """Match what changed (`vuln.dirty`), or with `full` (payload) every version and item: the weekly check, whose
    counts of changes should be zero. Changes of software lists and imports of feeds queue this job; at most one waits
    at a time (ADR 0042)."""
    full = payload.get("full", False)
    if not isinstance(full, bool):
        raise ValueError("`full` must be true or false")
    await ctx.fetch("vuln start match", store.START_MATCH)
    found = await ctx.fetch("vuln run match", store.RUN_MATCH, {"full": full})
    if not isinstance(found, dict):
        return {}
    changes = {k: v for k, v in found.items() if k in ("versions_changed", "opened", "closed", "updated")}
    if full and any(isinstance(v, int) and v > 0 for v in changes.values()):
        log.warning("the full match changed matches or exposures", extra=changes)
    log.info("match ended", extra={k: v for k, v in found.items() if isinstance(v, int)})
    # The items newly exposed (or moved) get their business reach now; the nightly job vuln.reach does the others.
    reached = await refresh_reach(ctx.fetch, None)
    await _analyze(ctx.fetch, sum(v for v in changes.values() if isinstance(v, int)),
                   ["vuln.exposure", "vuln.version_match", "vuln.ci_reach"])  # fmt: skip
    return {**found, "reach_items": reached}


async def _analyze(fetch: Fetch, rows: int, tables: list[str]) -> None:
    """Refresh the statistics after a large change (not after a small one): the ranked list needs them."""
    await fetch("vuln analyze", store.ANALYZE_AFTER, {"rows": rows, "tables": tables})


async def refresh_reach(fetch: Fetch, before: datetime | None) -> int:
    """Compute the business reach (ADR 0043) of the exposed items whose rows are older than `before`, or of those with
    none when `before` is None, in batches of `_REACH_BATCH` items (one transaction each). Returns how many items."""
    done = 0
    since = before if before is not None else "-infinity"
    for _ in range(_REACH_MAX_BATCHES):
        n = await fetch("vuln refresh reach", store.REFRESH_REACH, {"before": since, "limit": _REACH_BATCH})
        if not isinstance(n, int) or n == 0:
            break
        done += n
    return done


@register("vuln.reach")
async def reach(ctx: JobContext, payload: Payload) -> Result:
    """Compute again, for every item with an open exposure, the highest business criticality its failure reaches, per
    organization (nightly): relationships and criticality change. The ranking of vulnerabilities reads it."""
    if payload:
        raise ValueError("this job takes no payload")
    # The time of the database, not of this process: a row computed in this run is never older than it.
    started = await ctx.fetch("vuln reach start", store.DATABASE_NOW)
    if not isinstance(started, datetime):
        raise TypeError("the database gave no time")
    items = await refresh_reach(ctx.fetch, started)
    await _analyze(ctx.fetch, items, ["vuln.ci_reach"])
    log.info("reach computed", extra={"items": items})
    return {"items": items}


@register("vuln.snapshot")
async def snapshot(ctx: JobContext, payload: Payload) -> Result:
    """Write the daily counts of exposures of `day` (payload, `YYYY-MM-DD`, UTC); by default the day that just
    ended."""
    day = payload.get("day")
    if day is None:
        when = datetime.now(UTC).date() - timedelta(days=1)
    elif isinstance(day, str):
        try:
            when = date.fromisoformat(day)
        except ValueError:
            raise ValueError("`day` must be a date, YYYY-MM-DD") from None
    else:
        raise ValueError("`day` must be a date, YYYY-MM-DD")
    rows = await ctx.fetch("vuln snapshot", store.SNAPSHOT, {"day": when})
    return {"day": when.isoformat(), "rows": rows if isinstance(rows, int) else 0}
