# Review of PR #15: redundancy-aware failure impact and hardening

## Why

The owner reviewed the CMDB core (PR #15) and asked for failure impact analysis that knows about redundancy, not
only vulnerability reach, plus five fixes: impact blew up on dense meshes, `contains` did not carry impact upwards,
deleting a CI left its relationships active, every request opened a new PostgreSQL connection, and the `ltree`
privilege was undocumented.

## What changes

- Impact items carry a `severity`: `down` (no working provider left) or `degraded` (a redundant provider works).
  Redundancy is data: `rel_type.provider_mode` (`all_required`, `any_of`) and `rel_rule.impact_flows` (per class pair).
  The computation is one SQL function, `cmdb.impacted_by_set`. `GET /cis/{id}/impact?also_failing=` assumes more CIs
  failing at once.
- The impact walk is breadth first and visits each CI once.
- `application contains application_instance` carries impact upwards (instance to application to services).
- Deleting a CI soft-deletes its relationships in the same change set.
- The API keeps a connection pool sized by `CAIRN_DB_POOL_MIN` and `CAIRN_DB_POOL_MAX`; new dependency
  `psycopg-pool` (see `docs/dependencies.md`).
- The `ltree` privilege is documented in migration 0002 and the README.

## Out of scope

"Needs k of n" thresholds: see `design.md`. Any other `contains` pair keeps container-to-content flow.
