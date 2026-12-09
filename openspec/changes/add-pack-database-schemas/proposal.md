# Class pack: database schemas

## Why

Roadmap item 3.5, second class pack. It closes the gap "Database schemas and
DB servers" of the iTop comparison: Cairn had database instances only, so
an application depended on a whole instance, even when it used one schema of
a shared server. Decisions in
[ADR 0025](../../../docs/adr/0025-class-packs.md), section "Database
schemas".

## What changes

- Migration 0025 (metamodel data only):
  - a class `database_schema` with a size, a character set and an owner
    account
  - rules: a schema runs on one database instance; an application or an
    application instance depends on schemas; an instance may have a data
    flow to a schema
  - product owners get on schemas the rights they have on database
    instances
- Large seed: 100 schemas on the first 100 database instances, each used by
  the prod instance of one application.
- No API or UI change.

## Out of scope

- The HA evaluation through schemas (impact already goes through them).
- Tables, users and grants inside a schema.
