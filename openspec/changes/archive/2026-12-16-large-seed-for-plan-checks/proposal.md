# A large seed for query plan checks

## Why

Roadmap item 0.1. [docs/data-access.md](../../../docs/data-access.md) rule 7 asks for an `EXPLAIN (ANALYZE)` of
every heavy query on realistic seed data, and lists "no large seed" as a known gap. The demo estate has about 30
CIs: plans on it say nothing about an estate of a few thousand assets.

## What changes

- `src/cairn/demo_large.sql`: a fictional estate of about 5,000 CIs and 13,000 relationships over 2 datacenters
  (servers, VMs, VMware, Red Hat and Windows clusters, OpenShift workloads, databases, applications, instances,
  business services, software), with a mix of HA modes and some missing HA data. Names start with `demo-big-`.
  It is set-based (`generate_series`) and deterministic (no `random()`). The triggers stay on, so the data is
  validated and gets history like real data.
- `python -m cairn.demo --large` loads it after the small demo estate. It keeps the guard of `cairn.demo`: it
  refuses a database that holds real CIs. It is never run by the migrations, and the Helm chart does not run it.
- `tests/test_large_seed.py`: loads it into a fresh database, checks its size and shape, that a second load adds
  nothing, that two loads give the same data, and that impact and single points of failure run within a time limit.
- `docs/data-access.md`: says how to load the seed and check a plan on it.

## Out of scope

No migration, no API change, no UI. Making the single points of failure report faster (see the time measured in
the pull request) is a separate change.
