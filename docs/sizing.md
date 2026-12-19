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
[operations.md](operations.md)). Run `analyze;` after any big load too (the demo
seed does it, a direct `copy` does not): without statistics `cmdb.ha_eval` for all
hosts took 46 s instead of 2.6 s in the review.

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

## Measured: 50,000 items and 1,000,000 libraries (step p9s2, part 1)

How to load it: `python -m cairn.demo --scale` on a migrated database (about 4.5 minutes, see below). Sizes are
parameters: `--scale-param items=N`, `apps`, `packages`, `versions_per`, `list_items`, `cves`, `cves_estate`
(defaults in `SCALE_DEFAULTS` in `src/cairn/demo.py`). `--scale-upgrade PCT` plays one framework upgrade run.
The data is invented and the same at each load. About 3,000 applications with about 330 libraries each is an
assumption, not a fact about the estate. `--large` and its tests are unchanged. A small version (1,500 items) is
tested in `make check` (`tests/test_scale_seed.py`, about 6 s).

The slow-query report is `scripts/slow_queries_report.py` (about 25 minutes at this size, most of it the one
slow report). It asks the API what each screen asks, as an administrator and as a product owner, with row-level
security on, then prints per route p50 and p95, queries, pages read, rows read and the plan of the slowest ones.
The measures below come from it. Run it again at each review.

Conditions: PostgreSQL 18 in a container, `shared_buffers` 1 GB, `fsync` on, `auto_explain` and
`pg_stat_statements` on (this costs a little time), same machine as above (32 threads, 62 GB, **shared**; load
average between 2 and 27 at the start of the measures, noted in the report). `analyze` was run after the load and
after each upgrade run (the match job runs it too). Warm cache: nothing was read from disk.

| What | Value |
| --- | --- |
| Items | 50,023 |
| Library versions / "application holds library" lines / lists | 1,000,000 / 982,867 / 3,000 |
| CVEs / open exposures | 100,000 / 1,715,666 (about 572 for each of the 3,000 applications; see below) |
| Load, with `analyze` and the match job | 271 s (load average 27 at start) |
| Database size after the load | 1,195 MB (exposure 317 MB, package_version 171 MB, software_item 154 MB) |
| Match job, nothing changed | 22.5 s |
| One upgrade run (30% of the lists, 80% of their lines): the update | 3.4 s |
| The match job after it | 117.9 s (a second run: 4.1 s and 106.0 s) |
| Exposures after the first / second run | 1,984,821 / 2,089,700 |
| Database size after the two runs | 1,401 MB |
| Import of the biggest real SBOM (lgtm, 5.57 MiB, 5,176 components) | 0.62 s (a new instance, load average 2) |

Real SBOMs (Trivy 0.77.0, see `tests/data/vuln/real-sboms/README.md`), imported through the normal route:
cairn 106 components (50 not identified), keycloak 560 (1), postgres 84 (all 84: the image has no package
identifiers), lgtm 5,176 (30). All four were accepted. The biggest file uses 55% of the 10 MiB limit and 10% of
the 50,000 component limit, so both limits are enough for these images. The postgres image shows that an SBOM can
be accepted and still match nothing.

The 1.7M open exposures are an **assumption of the seed**, not a fact about the estate: about 572 for each
application. It drives the times of the CVE list (rows 3 and 4) and of the match job. A real estate with fewer
exposures per application would make these faster.

`demo_scale_vuln.sql` sets `session_replication_role = replica` for the filler statements, to load them without
the triggers and foreign keys. This needs a superuser, and while it is on nothing checks those rows. Use it only
on a throwaway database.

### Slowest screens at this size (p95, 15 runs alone, warm cache)

| # | Screen | p95 admin | p95 product owner | Cause (from the plans) |
| --- | --- | --- | --- | --- |
| 1 | Report: single points of failure | 233.5 s | 252.6 s | One statement from the API. The time (147 s of it at 50,000 items) is inside `cmdb.ha_eval`: the planner expects 1 row from `inst` and gets 17,017, so it compares whole steps row by row (joins in `src/cairn/migrations/0089_slow_queries.sql` lines 73, 91 and 146). It grows about with the square of the items: 7.4 s, 27.7 s and 147 s at 12,500, 25,000 and 50,000 items. With `enable_nestloop=off` it takes 2.9 s at 50,000. The walk per host (`impacted_by_set`) takes 5 s. The 345,297 "queries" the first report counted are nested calls of the helper function `class_under` (0.5 s of 30 s at 25,000 items), not requests from the API. Only 2 runs. |
| 2 | Datacenter page: impact | 7.5 s | 2.2 s | Walks the whole estate under the datacenter: 5.0M pages (admin). The 62,325 "queries" of the first report are nested calls inside the functions, not statements from the API; the top-level count was not measured again. |
| 3 | CVE list | 2.8 s | 0.13 s | One statement reads 1.9M rows and spills to disk (40,788 temp blocks read). |
| 4 | CVE list, critical | 2.4 s | 0.11 s | Same statement, same spill. |
| 5 | Datacenter page: graph | 1.9 s | 1.8 s | 3.6M pages for one answer: the same walk as the impact. |
| 6 | Software list | 1.5 s | 0.36 s | 1.8M rows read (admin) to count lines per library. |
| 7 | Software list, search | 0.82 s | 0.35 s | Same. |
| 8 | Home, to do | 0.88 s | 0.54 s | 326,615 pages for a product owner. |
| 9 | CVE page, most exposed | 0.48 s | 0.005 s | 530,000 pages. The 7,601 "queries" of the first report are nested calls, not statements from the API; the top-level count was not measured again. |
| 10 | Datacenter page: relationships | 0.18 s | 0.18 s | 81,499 pages for a product owner. |

Under the goal of 1 s: all other routes (item lists, search, trees, quality, other CVE and item pages), most
under 0.1 s. Over the goal: rows 1 to 6.

#### After the fixes of step p9s2 part 2 (50,023 items, warm, my own re-measure, admin / product owner)

| Screen | Before | After | What changed |
| --- | --- | --- | --- |
| CVE list | 1.74 s / 0.10 s | 0.85 s / 0.16 s | The open exposures are read once, not once per use. Same time on call 1 and call 8 of one connection (see below). |
| CVE list, critical | 1.48 s / 0.09 s | 0.89 s / 0.1 s | Same. First calls only. |
| Single points of failure | 233 s / 252 s | 6.3 s on calls 1 to 5, 7.4 s from call 6 (admin, my run); 7.9 to 8.3 s in the review | `ha_eval` joins steps with windows (about 1.6 s for all hosts, every call). The rest is the walk per host (63 walks). |
| Datacenter impact | 4.5 s / 1.5 s | 2.1 s / 1.5 s | Only the `ha_eval` gain. The walk of the biggest datacenter (19,935 rows) takes 1.3 s. |
| Datacenter graph | 1.13 s / 1.15 s | unchanged | Same walk. |
| Software list | 1.5 s / 0.36 s | 0.20 s / 0.36 s | Versions and items are counted for the page only. With a licence filter (`MIT`) it is 0.58 s, against 0.39 s before: the licences of all packages are read first, and that read is not cheaper. |

CVE list by call on one connection (my run, scale seed, `vuln.vulnerabilities_json`, admin; with row-level
security as a product owner of 1 org or 12 orgs): with a search, 1.25 s on call 1, 1.22 s on call 6, 1.20 s on call
8; without a search, 0.85 s, 0.83 s, 0.83 s; product owner, 12 orgs: 0.60 s and 0.39 s (with and without search),
the same on call 8; 1 org without search 0.18 s. The first version of this migration took 75 s from the 6th call
on one connection (PostgreSQL then reuses one generic plan). The function now sets
`plan_cache_mode = force_custom_plan`, and `tests/test_slow_screens.py` calls it 8 times, as administrator and as
product owner, with and without a search, and counts the rows removed by the join filter.

No index was added, so there is no price in disk or import time. Still over 1 s: single points of failure,
datacenter impact and graph (the walk), and the CVE list for an administrator with a search (1.2 s). Options for the
walk, none built: fence the two BFS branches of `impacted_by_set` (the planner joins `flow` first; measured gain
about 0.4 s of 1.3 s); one multi-source walk instead of one walk per host; paths only for the rows shown; a
precomputed table (refused by the brief). Not done: home to-do list, "most exposed" of a CVE page.

### 300 people (`scripts/load_test.py`, open mode, so **without** row-level security, one API process)

Load average 10 at the start. The mixes do not hold the heavy reports (rows 1, 2 and 5).

| Mix | Requests | p50 | p95 | Errors |
| --- | --- | --- | --- | --- |
| Daily (60 s, think 30 s) | 54.7 per s | 4.5 ms | 47 ms | 0 |
| CVE day (60 s), before the p9s2 fixes | 30.1 per s | 1.18 s | 4.97 s | 154 answers 503 |
| CVE day (60 s), after the p9s2 fixes (my run, no search, one API process) | 37.0 per s | 6.8 ms | 862 ms (CVE list p50 860 ms, p95 894 ms) | 0 |

In the daily mix the slow ones are the CVE list (p95 2.3 s), the home page (0.63 s, the to do list) and a CVE
page (0.5 s). On the CVE day the CVE list and the same slow statements block the pool, and every other request
waits: item pages go to a p95 of 10.5 s. The goal (p95 under 1 s) is met in the daily mix except for the CVE
list, and **not met** on the CVE day before the fixes. After them the CVE day has 0 errors and a p95 under
1 s for all requests (CVE list 894 ms). A reviewer measured the same mix on the branch before the plan fix with
one API process: all requests 1.04 to 1.05 s, CVE list 1.14 s (old code: 2.5 s and 3.8 s). The two series use a
different load average and are not the same run. The load tool sends no search and no row-level security
(open mode): a CVE list with a search costs 0.4 s more.

### The walk of the links (step p9s19, migration 0092)

Same seed (50,023 items), admin, 8 calls on one connection, load average 5 to 12 (shared machine), so trust the
rows more than the seconds. The cause: the walk joined the table of flows to every item, about 900,000 class
tests for each level of the walk. Now one `jsonb` map (type, class, class) gives the flow in one lookup, and a lean
walk (`cmdb.impact_tree`) is shared by the impact function and the single points of failure.

| Call | Before | After |
|------|--------|-------|
| Impact of `demo-big-dc-1` (19,935 items, depth 10) | 1.4 to 1.6 s | 0.65 s |
| Criticality of `demo-big-dc-1` (`effective_criticality`) | 1.4 s | 0.68 s |
| Single points of failure (2,547 rows) | 8.2 to 10.2 s | 1.85 s |
| `ha_eval` (30,244 candidates, 96,745 rows) | 2.9 s | 2.7 s |
| `ha_eval` for one VM | 20 ms | 24 ms |
| Impact statement of `store.py` on `demo-big-dc-1` | 1.93 s | 1.2 s |
| Graph statement of `store.py` (impact side) | 1.4 s | 0.67 s |

Not reached: single points of failure under 1 s. Of the 1.85 s, about 1.3 s is `ha_eval` (the scenarios, 30,244
candidates) and about 0.8 s is the walk of 313 starts; the datacenter cases are not the main cost, and a gain needs
no stored result, only a cheaper `ha_eval`. Also not reached: summary and criticality under 300 ms (the walk still
computes the paths and the severity that these two calls drop; they need a call to an ids-only function in
`store.py`, which this step may not edit). Old and new answers were compared on the seed (7 walks, the single
points of failure, `ha_eval`: no difference) and on 60 random small graphs (cycles, parallel links, optional and
degraded links, deleted items, depth 1, 2, 3 and 10; the single points of failure on 6 of them): no difference,
except that `via` may name another type when two links join the same pair (the old function chose one at random
too).

### Library versions nobody uses

After the load, 631,200 of the 1,000,000 versions (63%) have no line. This comes from the seed (many versions of
few common libraries) and is a guess for the real estate. After the upgrade runs the number stayed near
615,000 to 633,000, because upgrades also move lines onto versions that nobody used. The table and indexes of
versions take 171 MB, so the unused ones cost about 100 MB of disk, a share of the cache and of the index
scans, and the match job reads them. I did **not** measure what removing them would gain.

Proposal (not built): a job that deletes versions with no line, no CPE line, no match row and no exposure for 30
days, in batches, then runs `analyze`. Packages stay. A version that comes back is created again by the import.

### Not measured at this size

- A database that is cold (restart) or on slow disk.
- The product owner on the CVE day, and the load tool with row-level security (it needs a real sign-in). Product owner times above come from the report script, alone.
- The heavy reports (rows 1, 2, 5) with 300 people: not measured.
- Fixes: part 2 of the step.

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
