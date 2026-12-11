# Data quality rules and their run

## Why

Roadmap phase 6, item 6.4, step 7 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.0, 3.3 and 6).
People want to know which items are wrong ("an active application with no
owner", "a virtual machine that runs on no host"), for how long, and how
the count moves day by day. The owner decided (design section 7): the
screens and words say "Data quality" ("audit" is the log of API calls);
six example rules are seeded, turned on, at severity medium; the daily
counts are kept for ever; the rules run every night in the worker on the
whole CMDB, and each finding carries the organization of its item, which
a policy filters. The choices are in
[ADR 0056](../../../docs/adr/0056-data-quality-rules-run-on-the-whole-cmdb.md).

## What changes

- Migration 0061: `reporting.quality_rule`, `quality_finding`,
  `quality_daily`, `quality_run`, their triggers (rights: administrators
  only; every write is a version in `reporting.history`; the scope and the
  test must pass the engine's check), row level security and policies, six
  seeded rules, the job schedule `reporting_quality_run` (every night at
  02:30 UTC), and the functions the API and the job call. The filter
  engine gets a third mode, `ids` (`cmdb.filter_sql`). No SECURITY DEFINER
  function.
- Job kind `reporting.quality_run` (`cairn.reporting.jobs`): one set-based
  statement per rule, each in its own transaction with a time limit of 60
  seconds. A rule that fails is marked broken; the others go on.
- API: `GET /quality-rules`, `POST /quality-rules`, `GET`, `PATCH`,
  `DELETE /quality-rules/{code}`, `POST /quality-rules/run` (run now),
  `GET /quality/summary`, `GET /quality/runs`. OpenAPI and the UI client.

## Out of scope

- The screens "Data quality", the page of a rule, the section of the item
  page, the error list of a rule and its export, and `GET
  /cis/{ci_id}/quality` (step 8).
- Fields of other modules in rules (design question 10).
