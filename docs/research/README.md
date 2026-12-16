# Research material

Reference material from the studies that led to Cairn. Nothing here is
imported or run by the application.

- `schema/starter_schema.sql`: the reference PostgreSQL 16 DDL behind
  [the data model principles](../data-model.md): metamodel, CI supertable,
  typed relationships, identification and reconciliation, history, impact
  queries.
- `schema/demo_seed.sql`: sample data that exercises it (class inheritance,
  duplicate serial rejection, history, impact analysis through a cycle).
- `ui-testing/`: notes on a talk about faster UI testing via property-based
  exploration (Bombadil, Antithesis); `notes-faster-ui-testing.md` is the
  extracted summary, and `application-to-cairn.md` maps it onto the e2e
  suite.

Load both into a scratch database to explore:

```sh
psql -d scratch -f docs/research/schema/starter_schema.sql
psql -d scratch -f docs/research/schema/demo_seed.sql
```
