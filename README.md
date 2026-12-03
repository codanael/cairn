# Cairn

An on-premises CMDB: the configuration items of our estate, how they depend
on each other, who owns them and what software they run, reconciled from the
tools we already have. Built to answer one question fast when a new CVE
drops: which business services are at risk, and what do we fix first?

- [Vision and scope](docs/vision.md)
- [Data model principles](docs/data-model.md)
- [Decision records](docs/adr/): PostgreSQL core, tech stack, modular monolith with SQL first, dependency policy
- [Dependencies](docs/dependencies.md)
- [Rules for agents](AGENTS.md) and the [constitution](CONSTITUTION.md)

Cairn is built with the [software factory kit](https://github.com/codanael/software-factory):
the owner writes intents as issues, agents turn them into specs, code and
tests, and `make check` gates every change.

## Database

Cairn needs PostgreSQL 18 and an empty database. `python -m cairn.migrate` creates the schema from the versioned
migrations. The first migration runs `create extension ltree` (class inheritance), which needs the
CREATE privilege on the database for the migration role (`ltree` is a trusted extension, no superuser needed).
Migration 0006 does the same with `pg_trgm` (search of CIs by name, also a trusted extension). On an external
PostgreSQL where the role lacks this privilege, the DBA runs `create extension ltree; create extension pg_trgm;` in
the Cairn database beforehand: the migrations then skip them. If not, the migration Job fails and Helm keeps the
previous release.

The API keeps one connection pool per process, sized by `CAIRN_DB_POOL_MIN` (default 1) and `CAIRN_DB_POOL_MAX`
(default 10); the sum over all replicas must stay under the PostgreSQL `max_connections`.

## Status

Bootstrapping: context, decisions and the factory are in place; no
application code yet.
