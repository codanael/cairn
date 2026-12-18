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
   --duration 60 --think 3`.

Each user sends one request, then waits 0.5 to 1.5 times `--think` seconds.
About 94 requests in 100 are reads (item, search, relationships, impact,
dependencies, history, graph, home, vulnerabilities, a filter query). About
6 in 100 are writes (a note, a change of criticality, a new item). The tool
prints, for each route, the count, the errors and the p50, p95 and p99 in
milliseconds, then the requests per second.

The tool writes to the database. Use it only on a throwaway database.

## Machine and data

- CPU: AMD Ryzen 9 7950X, 16 cores (32 threads). Memory 62 GB.
- The machine was shared with other work during every run (load average
  between 6 and 12 on 32 threads). Treat the latencies as a little pessimistic.
- API: one `uvicorn` process (the same command as the image), in the check
  image, with the default pool (1 to 10 connections). No CPU limit.
- PostgreSQL 18.7 (the `postgres:18` image), default `shared_buffers` (128 MB),
  `fsync` off, `max_connections` 100. Local network (host network), so no
  network delay. A real database on another host adds its round trip to
  each of the 1 to 3 statements of a request.
- The load tool ran on the same machine, in one Python process with 300
  threads.
- Data: the large seed. At the end of the runs the database had 6,253 items
  (5,794 from the seed, about 460 created by the runs), 16,052 relationships,
  and 6,909 history rows. Size on disk: 73 MB. The seed has no CVE data, so
  the vulnerability list is empty and is fast. A real estate with
  vulnerabilities will be slower on that route.

## Measured: 300 people

Run: 300 users, 60 s, think time 3 s (about 100 requests per second, which is
the load of 300 people who each act every 3 s).

| Route | Requests | Errors | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|
| GET /cis/{id} | 1535 | 0 | 1.9 | 2.9 | 4.0 |
| GET /cis/{id}/dependencies | 305 | 0 | 4.9 | 10.6 | 15.1 |
| GET /cis/{id}/graph | 217 | 0 | 30.9 | 53.9 | 60.7 |
| GET /cis/{id}/history | 296 | 0 | 2.5 | 4.3 | 5.2 |
| GET /cis/{id}/impact | 562 | 0 | 17.2 | 50.8 | 58.9 |
| GET /cis/{id}/relationships | 608 | 0 | 1.8 | 2.8 | 3.6 |
| GET /cis?q= | 1164 | 0 | 3.0 | 5.0 | 6.1 |
| GET /home/attention | 308 | 0 | 2.5 | 4.1 | 5.2 |
| GET /vulnerabilities | 232 | 0 | 2.6 | 4.3 | 5.4 |
| PATCH /cis/{id} | 136 | 0 | 4.0 | 7.0 | 9.7 |
| POST /cis | 67 | 0 | 4.1 | 5.9 | 7.9 |
| POST /cis/{id}/notes | 189 | 0 | 2.8 | 4.6 | 103.3 |
| POST /search/cis | 367 | 0 | 3.4 | 4.8 | 5.9 |
| All | 5986 | 0 | 2.7 | 27.0 | 49.3 |

99.7 requests per second. During the run (sampled every 4 s):

- The API used 12% to 16% of one core and 108 to 112 MiB of memory.
- PostgreSQL used 30% to 67% of one core and 290 to 450 MiB of memory
  (its cache grows while it runs).
- The database had 6 to 8 connections open.

## Measured: how far one API process goes

Run: 300 users, 40 s, think time 0.3 s (a stress run, ten times the load).

- 863 requests per second, 0 errors in 34,606 requests.
- p50 33 ms, p95 139 ms, p99 187 ms for all routes.
- The API process was at 91% to 97% of one core: it is the limit. PostgreSQL
  used 3 to 5 cores. The database had 11 connections open (the pool is 10).
- The load tool is one Python process and shares the machine, so the real
  limit of the API may be a little higher.

## Measured: slow routes (not tuned)

Each timed twice by hand with `curl`, on the same data, no other load.

| Route | Time | Note |
|---|---:|---|
| GET /reports/single-points-of-failure | 8.4 s and 8.2 s | the whole estate; the test limit is 60 s |
| GET /cis/{datacenter id}/impact | 1.40 s and 1.39 s | the answer is 1.4 MB |
| GET /cis/{server id}/impact | 0.04 s | one server |

These routes are not in the mix. A few people who open the single points of
failure report at the same time use several seconds of database CPU each.
They are a candidate for a later step. This step does not change them.

## What follows (estimates)

These numbers come from the measurements above, with a margin. Check them on
the real estate and the real database host.

- **API CPU.** At 100 requests per second one process used 12% to 16% of a
  core. Request 250 m and limit nothing or 1 core. The chart's default CPU
  request of 50 m is lower than what the run used.
- **API memory.** The process used about 110 MiB after 35,000 requests. The
  chart's request of 128 Mi and limit of 512 Mi are enough. Memory did not grow
  during the stress run.
- **API replicas.** One replica carries 300 people (it used 15% of a core and
  has room for about 8 times the load). Use 2 replicas for availability, not
  for speed. Each replica is one `uvicorn` process, so it never uses more
  than about one core.
- **Worker.** Not measured: the runs did not run jobs. Keep the chart's
  default (1 replica) and watch it.
- **Database CPU.** About 0.5 core for 300 people. Plan 2 cores, so that
  reports and the recon jobs have room.
- **Database memory.** The 73 MB database fits in memory many times. Plan 2 GiB
  for the server, and `shared_buffers` of 25% of it. Plan more as the data
  grows: the history table grows with every change.
- **Database connections.** Each API replica opens up to 10 (`CAIRN_DB_POOL_MAX`).
  Each worker opens up to 4. Plan `max_connections` of at least
  10 x API replicas + 4 x worker replicas + 20 (migration Job, backups, an
  administrator). For 2 API replicas and 1 worker, 44. The default of 100 is
  enough.

## What was not measured

- A real network and a database on another host.
- Sign-in with OIDC (the runs used `CAIRN_AUTH_MODE=open`): checking a token
  adds work to each request.
- The worker, the sync jobs and the feed imports running during the load.
- A database with real CVE data, attachments or years of history.
- More than one API replica.

## The restore test

`tests/test_restore.py` fills a database, takes a dump with `pg_dump`
(custom format), restores it with `pg_restore` in an empty database, and
checks that migrations are up to date, every table has the same rows, the
history is there, constraints and triggers still refuse bad data, the
identity sequences continue after the highest id, and a new item can be
created. It needs `pg_dump` and `pg_restore` of PostgreSQL 18 on the path or
next to `initdb` (`PG_BIN`).
