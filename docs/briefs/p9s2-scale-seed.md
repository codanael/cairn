# Brief p9s2, part 1: test data at the real size, and what is slow on it

Design: "Size goals", "Real SBOMs in the test data" and "Regular SQL reviews"
in [phase9-usability.md](../design/phase9-usability.md). This part builds the
data and measures. Part 2 fixes what is too slow.

## To build

1. **A seed of 50,000 items** (`cairn.demo`, a new size next to `--large`):
   realistic names, owners, organizations, locations, links and life-cycle
   states. The same input gives the same data. Names are invented: no real
   person, company or host. It loads with set-based SQL, in minutes.
2. **Libraries at the size of the goals:** 1,000,000 library versions and
   1,000,000 lines "this application holds this library". An application has
   some hundreds of libraries, many applications share the common ones, and
   one upgrade of a framework changes most versions of a list. A run of
   upgrades replaces many lists.
3. **CVE data** that gives a realistic number of open exposures on it.
4. **Real SBOMs** as an extra data set: Cairn, Keycloak, PostgreSQL and a Go
   monitoring image, through the normal import. Keep the files in the
   repository small: a compressed or cut file is fine when it keeps what makes
   it special. They are public images; say where each comes from.
5. **A report of the slowest queries**: a script that asks the API what each
   screen asks, and lists for each query the time, the pages read, the rows
   read against the rows returned, and the plan of the worst ones. It runs in
   some minutes and can be run again at each review.

## To measure

- Every list, item page, dashboard, search, report and CVE screen: p50 and p95
  alone, then with 300 people (`scripts/load_test.py`). Goal: p95 under 1 s.
- The time and size of the load, of one large import, of the match job and of
  a run of upgrades. The size of the database.
- Library versions that nobody uses any more after the upgrades: how many, and
  what they cost. Propose a cleanup; do not build it here.
- The limit of 10 MiB for an SBOM, against the real files.

## Not in this part

Fixes of slow queries (part 2), and changes of screens (p9s3 and later).

## Done when

- The new seed loads in one command and a small version of it is tested in
  `make check` in under 30 s. The full size is not part of `make check`.
- `docs/sizing.md` has the numbers, with how they were measured, and a ranked
  list of what is too slow, with the cause when it is known.
- `docs/roadmap-state.md` is up to date.
