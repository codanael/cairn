# Brief p9s1, part 1: slow queries

Plan: [phase9-usability.md](../design/phase9-usability.md), row p9s1.
Measurements: [sizing.md](../sizing.md).

## To build (migration 0089)

1. After a large import or match, Cairn refreshes the table statistics it
   needs (`analyze`) by itself. Only after a large change, never on each run.
   Without it the CVE list took a minute and other requests got 503. Also look
   at why one query plan can be that bad, and make it robust if it is simple.
2. `GET /reports/single-points-of-failure` took 8 s on 5,794 items.
   `cmdb.ha_eval` expects 1 row from the CTE `inst` and gets 5,227, so it scans
   `cmdb.ci` about 10,000 times.
3. `GET /cis/{id}/impact` of a datacenter took 1.2 s for 1.4 MB, and the item
   page calls it. Make the page ask for what it shows (counts, the first
   lines). Adding an optional parameter is fine; a breaking change is not.

## Rules

Same answers as before, proven on the large seed. `docs/data-access.md` is
binding: full definitions, a plan check for each query. Then correct
`docs/sizing.md`, `docs/operations.md` and "Before the first installation" in
`docs/roadmap-state.md`.

## Done when

Tests count work, not time. The CVE load right after an import gives no error.
`make check` passes.
