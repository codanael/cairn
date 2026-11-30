# ADR 0001: PostgreSQL as the system of record

- Status: accepted
- Date: 2026-11-30

## Context

A CMDB mixes three shapes of data: a typed but extensible set of classes and
attributes, a graph of dependencies, and a long history of changes. We asked
whether a graph, document or columnar engine would fit better than a
relational one.

Every CMDB studied stores its live data in a relational database: iTop, GLPI,
NetBox, Nautobot, CMDBuild, i-doit and Ralph among open-source tools,
ServiceNow and Micro Focus uCMDB among commercial ones. Impact walks in a
CMDB are short (under 10 hops) over thousands to low millions of edges, which
recursive SQL handles well.

## Decision

- PostgreSQL (17 now, 18 once packaged for our RHEL) is the only system of
  record.
- Flexible attributes use JSONB with GIN and expression indexes, trees use
  `ltree`, fuzzy search uses `pg_trgm`, and history uses range exclusion
  constraints (`btree_gist`).
- Graph traversal uses recursive CTEs over a typed relationship table.

## Consequences

- One engine to run, back up and secure on-prem.
- Columnar storage (ClickHouse or DuckDB) is not used for live data. It may
  be added later, fed from PostgreSQL, for years of snapshots and discovery
  analytics.
- A graph database (e.g. Neo4j) stays optional, as a read-only copy, only if
  heavy path analysis is ever needed.
