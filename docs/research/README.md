# Research material

Reference material from the studies that led to Cairn. Nothing here is
imported or run by the application.

- `schema/starter_schema.sql`: the reference PostgreSQL 16 DDL behind
  [the data model principles](../data-model.md): metamodel, CI supertable,
  typed relationships, identification and reconciliation, history, impact
  queries.
- `schema/demo_seed.sql`: sample data that exercises it (class inheritance,
  duplicate serial rejection, history, impact analysis through a cycle).
- `itop-feature-comparison.md`: every iTop feature, marked as have, partial
  or missing in Cairn, with the gaps that matter most for a CMDB.

Load both into a scratch database to explore:

```sh
psql -d scratch -f docs/research/schema/starter_schema.sql
psql -d scratch -f docs/research/schema/demo_seed.sql
```
