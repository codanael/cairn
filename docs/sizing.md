# Sizing

What 300 people need from Cairn, and how to measure it again. A number
marked "measured" came from a run described here. A number marked
"estimate" is a calculation from measured numbers, not a measurement.

## Run the load tool

The tool is [scripts/load_test.py](../scripts/load_test.py). It uses only
the Python standard library and is not part of `make check`.

1. Start a throwaway PostgreSQL 18 and migrate it:
   `CAIRN_DATABASE_URL=<url> python -m cairn.migrate`.
2. Load the large seed: `python -m cairn.demo --large`.
3. Start the API with `CAIRN_AUTH_MODE=open` (the tool sends no token), for
   example `uvicorn --factory cairn.main:create_app --port 18090`.
4. Run `python3 scripts/load_test.py --url http://127.0.0.1:18090 --users 300
   --duration 60 --think 30`. Use `--mix cve` for the CVE scenario below.

The tool needs about 6 open files per person. It raises its limit as far as
the system allows and stops with a message if that is not enough. Do the
same (`ulimit -n`) for the API process.

The tool writes to the database. Use it only on a throwaway database.

### What one person does

A person opens a page, which is a burst of requests (the item page sends 7
to 10, partly in parallel, at most 6 at once). Then the person reads for a
thinking time, chosen between 0.5 and 1.5 times `--think`, and opens the
next page. The daily mix is: item page 55%, list 20%, home 12%, CVE list 4%,
CVE page 3%, write 6%.

**The thinking time is an assumption.** Nobody measured how long people
read a page. This page gives two values: 30 s (calm use) and 10 s (busy
use). A load of "300 people" means a very different request rate for each.

The tool counts only good answers (status 2xx) in its percentiles. Errors
are printed apart, by route and status (status 0 means no answer). A slow
answer delays the next page of the same person, so when the system is
overloaded the percentiles are too low (the load drops as it slows down).

## Machine and data

- CPU: AMD Ryzen 9 7950X, 16 cores (32 threads). Memory 62 GB.
- **The machine was shared** with other work during every run (load average
  between 8 and 18 on 32 threads). Treat latencies as a little pessimistic.
- API: one `uvicorn` process in the check image, default pool (1 to 10
  connections), no CPU limit. PostgreSQL 18, default `shared_buffers`
  (128 MB), `max_connections` 100, **`fsync` off**. A real database writes to
  disk, so writes there are slower than the writes below. Local network, so
  no network delay: a database on another host adds its round trip to each
  of the 1 to 3 statements of a request.
- The load tool ran on the same machine, in one Python process with one
  thread per person.
- Data: the large seed, 5,794 items. The "CVE data" rows add about 200,000
  open exposures (the setup of `tests/test_vuln_match_scale.py`, then
  `vuln.run_match(true)`).
- `CAIRN_AUTH_MODE=open`. **Open mode also skips row-level security.** A
  caller who sees only part of the estate (the `cairn_scoped` role) costs
  more per query. That was **not measured**: it needs a real OIDC issuer
  (https and keys), which a throwaway run does not have.

## Measured: 300 people, daily mix

Each run is 300 users for 60 s. No errors in any of them.

| Thinking time | Good requests per second | p50 ms | p95 ms | p99 ms | Item page p50 / p95 ms |
|---|---:|---:|---:|---:|---:|
| 30 s | 57.5 | 4.8 | 20.6 | 46.1 | 9.9 / 54.3 |
| 10 s | 173.2 | 5.2 | 39.9 | 91.3 | 12.0 / 80.2 |

Slowest routes of the 30 s run: `GET /home/todo` (p50 44 ms),
`GET /cis/{id}/impact` (p50 22 ms) and `GET /cis/{id}/graph` (p50 13 ms).
Others are 2 to 6 ms.

Sampled every 4 s:

| | 30 s | 10 s |
|---|---|---|
| API CPU (of one core) | 0% to 10% | 0% to 25% |
| API memory | 111 to 115 MiB | 117 to 123 MiB |
| PostgreSQL CPU (of one core) | 0% to 25% | 0% to 74% |
| Database connections | 8 to 10 | 10 |

An idle pause of more than 5 s closes the connection on the server side
(uvicorn). The tool opens a new one in that case. A short run with 3 people
and a pause of 8 s gave 0 errors.

## Measured: how far one API process goes

Run: 300 users, 30 s, thinking time 1 s (a stress run).

- 862 good requests per second, 0 errors in 26,415 requests.
- p50 476 ms, p95 792 ms, p99 1.35 s. **These are too low**: people wait for
  the answer before they send the next page, so the real wait is longer.
  Item page p50 1.07 s, p95 2.04 s.
- The API process was at 63% to 97% of one core: it is the limit. PostgreSQL
  used 1.8 to 3.2 cores. All 10 pool connections were busy.
- The load tool shares the machine, so the real limit may be a little
  higher.

## Measured: the pool of 10 and the slow report

`GET /reports/single-points-of-failure` takes about 8 s (the whole estate).
Each running call holds one of the 10 pool connections for all that time.
Run on the large seed, with probes of `GET /classes` sent while the calls ran:

| Calls at once | Time of each | 20 probes of /classes |
|---|---|---|
| 1 | 8.1 s | 20 answered |
| 5 | 8.3 to 8.7 s | 20 answered |
| 10 | 8.8 to 9.1 s | **20 refused (503)** |

**So one replica does not carry 300 people if 10 of them open this report at
the same time:** every other request gets 503 until it finishes. At most 5
open calls left room. **No screen of the UI calls this route today**, so only
a direct API caller can do this. The route is not changed in this step. It
is a candidate for a later step (a limit per route, or a separate pool).

**Step p9s1 made the report faster.** The cause was a bad row estimate in
`cmdb.ha_eval`: the planner expected 1 row from the instances and got 5,227,
so it chose nested loops that scanned `cmdb.ci` about 10,000 times. Migration
0089 reads the instances once for the application step. On the large seed
the report now takes about 3 s (before: 7.7 s; `ha_eval` for all hosts 2.5 s,
before 7.6 s), with the same 207 rows. Pages read by `ha_eval` for every host
of the large seed: 0.51 million (before: 2.02 million). Measured again with
the new report, probes of `GET /classes` sent while the calls ran:

| Reports at once | Time of each report | Light requests | 503 |
|---|---|---|---|
| 5 | 3.3 s | 0.02 s or less | none |
| 10 | 4.4 to 4.7 s | wait about 3.9 s | none |

The wait for a pool connection is limited to 5 s. With 10 reports at once the
light requests already wait 3.9 s, so **on a slower machine 503 can come
back.** The pool and the route are still not changed.

## Measured: CVE data (200,000 open exposures)

- `vuln.run_match(true)` took 7.0 s here.
- `GET /vulnerabilities?limit=50` alone: 0.20 to 0.23 s.

Scenario: the day a new CVE drops. Many people open the CVE list, then the
CVE pages (`--mix cve`: CVE list 40%, CVE page 40%, item page 20%). 300
users, 60 s.

| Thinking time | Good requests per second | Errors | CVE list p50 / p95 ms | CVE page p50 / p95 ms | PostgreSQL CPU |
|---|---:|---:|---|---|---|
| 10 s | 107.5 | 0 | 285 / 328 | 12 / 20 | 0.2 to 4.8 cores |
| 30 s, old statistics | 8.2 | 1,419, all 503 | 198 / 57,802 | 14 / 35 | 0.7 to 10 cores |
| 30 s, after `analyze` | 32.2 | 0 | 240 / 255 | 9 / 28 | not sampled |

In the 10 s run, the CVE list costs 285 ms of database time and each of
the 300 people opens it every 10 s or so. One replica handled it, using up
to 29% of one core.

**The failed run had old table statistics.** It started right after the data
was loaded, before PostgreSQL had counted the new rows, and some queries of
the CVE list took up to 57 s. They filled the pool, and the requests behind
them got 503. Measured on fresh databases with autovacuum off, 300 users,
25 s, thinking time 30 s:

- without `analyze` after the load: 386 errors, CVE list p95 53 s;
- with `analyze` after the load, before the first request: 0 errors, CVE list
  p95 255 ms (the row above).

Autovacuum refreshes the statistics by itself, but only some time after a
large change. Since step p9s1 Cairn runs `analyze` on the tables a job
changed, at the end of the job, when the job changed 10,000 rows or more
(`jobs.analyze_after`, migration 0089). The vulnerability match refreshes
`vuln.exposure` and `vuln.version_match` before the reach, and `vuln.ci_reach`
after it. The feed import and a reconciliation run do the same for their
tables; a run with many software lists refreshes the software tables even if
few items changed (a list counts as 1,000 rows). A run that only planned
changes nothing, and a failed `analyze` is logged and does not fail the job.
A small run does nothing. Not covered: the CSV import of items by the API
(it does not analyze), and a restore (run `analyze;` yourself, see
[operations.md](operations.md)).

**Measured through the real jobs.** Each case: a fresh database, the large
seed, autovacuum off, 300 users, `--mix cve`, thinking time 30 s, 60 s, started
as soon as the jobs ended. The worker ran a reconciliation run of 12,000 new
items (pushed with `python -m cairn.recon.load`) and `vuln.match` (full),
which opened 200,000 exposures. No manual `analyze`. The control is the same
run with `jobs.analyze_after` replaced by a function that returns false (in
the setup only).

| Case | Good requests per second | Errors | CVE list p50 / p95 ms |
|---|---:|---:|---|
| With the refresh of the jobs | 37.6 | 0 | 268 / 326 |
| Control, refresh disabled | 8.8 | 1,385 | 244 / 56,031 |

So the CVE list works under load right after a large import because of the
refresh, and fails without it. The CVE list tables (`vuln.vulnerability`,
`vuln.software_item`) were not analyzed in either case: they were loaded by
bulk SQL (the setup of `tests/test_vuln_match_scale.py`: 2,000 hosts with
100,000 installs, the feed of 200,000 vulnerabilities), not by a job, because
a feed import needs a mirror. Only the exposures, the matches, the reach and
the items came from the real jobs. We did not repeat each case.

## What follows (estimates)

These numbers come from the measurements above, with a margin. Check them on
the real estate and the real database host.

- **API CPU.** With 300 people, one process used up to 10% (30 s) or 25%
  (10 s) of a core. Request 250 m and limit nothing or 1 core. The chart's
  default CPU request is 50 m (the worker's is 20 m), lower than what the
  runs used. The chart is not changed: the installer should set 250 m for
  the API in `values.yaml` for an estate of this size.
- **API memory.** About 110 to 125 MiB, 154 MiB after the stress and CVE
  runs. The chart's request of 128 Mi and limit of 512 Mi are enough.
- **API replicas.** One process never uses more than about one core, and
  holds at most 10 database connections (see the pool test above). Use 2
  replicas for availability, and watch slow calls: a few of them can use up
  one replica's pool.
- **Worker.** Not measured: the runs did not run jobs. Keep the chart's
  default (1 replica) and watch it.
- **Database CPU.** 0.25 to 0.75 core for the daily mix. Up to 5 to 10 cores
  for a short time in the CVE runs with 200,000 exposures. Plan 4 cores.
- **Database memory.** The memory of the PostgreSQL processes reached 1.1 GB
  in the stress run and 2.2 GB with the CVE data (shared memory counted
  twice, so it is less). Plan 4 GiB for the server, and `shared_buffers` of
  25% of it. The history table grows with every change.
- **Database connections.** Each API replica opens up to 10
  (`CAIRN_DB_POOL_MAX`) and each worker up to 4. Plan `max_connections` of
  at least 10 x API replicas + 4 x worker replicas + 20 (migration Job,
  backups, an administrator). For 2 API replicas and 1 worker, 44.
  Two more cases (estimates, not measured):
  - **During a rolling update** old and new pods run together, so count the
    replicas twice (up to 20 x API replicas, and the same for the worker).
    The worker has 60 s to stop (`terminationGracePeriodSeconds`).
  - **`/readyz`** opens its own connection each time (`db.ping`), outside the
    pool. Each probe is one short extra connection per replica, so the
    "20" of spare room matters.

## What was not measured

- A caller with row-level security (`cairn_scoped`): needs OIDC.
- A real network, a database on another host, and `fsync` on.
- Sign-in with OIDC: checking a token adds work to each request.
- The worker, the sync jobs and the feed imports running during the load.
- Attachments or years of history.
- More than one API replica.

## The restore test

`tests/test_restore.py` fills a database (with an attachment and history),
takes a dump with `pg_dump` (custom format) and restores it with
`pg_restore` into a second, fresh cluster. Order matters, as in
[operations.md](operations.md#backup-and-restore): create the role
`cairn_scoped` and its grant first, then restore. The test does the same.

It then compares source and restored database: schemas, tables, columns
(including the generated column `ci_history.org_id`), row-level security
flags and policies, grants, constraints, triggers, indexes, functions, the
row count of every table in every Cairn schema, and a hash of `ci_history`.
It also checks that bad data is still refused, that identity sequences
continue after the highest id, and that a new item can be created. A second
test breaks the restored copy in nine ways (for example a dropped policy or
grant) and checks that the comparison notices each one. It needs `pg_dump`
and `pg_restore` of PostgreSQL 18 (the check image has them).
