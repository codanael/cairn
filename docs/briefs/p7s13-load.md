# Brief p7s13, part 2: restore test and load test

Plan: [phase7-steps-11-15.md](../design/phase7-steps-11-15.md), row p7s13.

## Goal

We know that a database restored from a dump works, and what 300 people need.

## To build

- A restore test in `tests/`: fill a database through the normal code, take a
  dump with `pg_dump`, restore it in an empty database with `pg_restore`, then
  prove that Cairn works on it: the migrations say "up to date", the data and
  its history are there, the constraints and triggers still refuse bad data,
  and a new item can be created (the sequences are right).
- A load tool outside `make check` (the standard library and what the project
  already has; no new dependency) that plays 300 people on the large seed with
  a realistic mix of reads and some writes, and prints requests per second,
  errors and the p50, p95 and p99 of each route.
- `docs/sizing.md`: how to run the tool, the machine and data used, the
  measured numbers, and the CPU, memory, replicas and database connections that
  follow from them. Say what is measured and what is an estimate.

## Not in this step

Speeding up slow routes: report them. The operator guide (part 1). A change to
the CI files or the `Makefile`.

## Checks to add

- The restore test. If the check image has no `pg_dump`, stop and report it: do
  not skip the test and do not change `ci/`.
- A small test of the load tool that counts work (no wall-clock limit).

## Done when

The new tests, ruff, mypy and the Markdown lint pass, and the load tool ran once
against a local database and its real numbers are in `docs/sizing.md`.
