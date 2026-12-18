# Brief p7s13, part 1: operator guide

Plan: [phase7-steps-11-15.md](../design/phase7-steps-11-15.md), row p7s13.

## Goal

A team that has never seen Cairn can install it on OpenShift, upgrade it, go
back, and know what to back up. A database team runs PostgreSQL and the
backups: the guide says what Cairn needs from them.

## To build

- `docs/operations.md`, linked from `README.md` and `deploy/README.md`:
  - installation with an external PostgreSQL (version, extensions, roles and
    rights, connection settings, TLS), with the chart alone;
  - every setting: name, meaning, default, chart value, and if it is a secret;
  - upgrade and rollback: the order, what happens to migrations, and what to do
    when the old version cannot run on the new schema;
  - what the backup must hold (the database, and anything stored outside it),
    and the steps after a restore;
  - retention: what Cairn deletes by itself, when, and the setting for it.
- Correct the status part of `README.md`.
- Link to `deploy/README.md` and `docs/monitoring.md`; do not copy them.

## Facts

Read every fact in the code, the chart or the migrations. If the code does not
answer, write it in the report as an open question, never as a guess.

## Not in this step

The company Keycloak (it waits for the owner's answers), sizing and the restore
test (part 2, `docs/sizing.md`), new settings, changes to behaviour.

## Checks to add

- Every setting the code reads is in the guide, and every setting in the guide
  is read by the code. The message says what to fix.
- Every setting can be set through the chart, or the guide says it cannot.

## Done when

The new tests, the chart tests, ruff, mypy and the Markdown lint pass.
