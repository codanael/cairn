# ADR 0035: Reconciliation: the connector toolkit and the sync of people and teams

- Status: proposed
- Date: 2026-12-10

## Context

Step 9 of phase 4 (roadmap 4.5, part 1). The LDAP, vCenter and OpenShift
connectors (steps 10 to 12) need one way to send records, to run in the
worker on a schedule, and to keep their secrets out of the database. The
directory gives people and teams, which are not items (ADR 0015): the
engine of items (map, match, claims, apply) does not fit them.

Facts that shape the choices:

- The push API (ADR 0028) already takes records in batches and checks the
  counts at the end.
- No new SECURITY DEFINER function, and no new dependency (ADR 0004).
- Jobs run each statement in its own transaction; a job result is readable
  by every role (ADR 0017).
- With the check of writes on, only an administrator changes the members of
  a team that holds a grant (migration 0016).

## Decision

- **One toolkit, two sinks.** `cairn.recon.sdk` (standard library only)
  holds `Record`, the `Connector` and `Sink` protocols and
  `run_connector`. `HttpSink` calls the push API with a bearer token and
  follows no redirect. `DbSink` (`cairn.recon.collect`) calls the same SQL
  functions in the worker, each call in its own transaction opened as the
  source (subject, roles, origin `sync`). The rights and checks are the
  same on both paths. The bundle loader uses `HttpSink`.
- **`run_connector` owns the run.** Batches of at most 5,000 records (and
  about 8 MB), counts by type, `complete`, and `abort` on any error. A key
  sent twice is refused before it is sent. It logs counts only.
- **Built-in connectors run as the job `recon.collect`.** The payload holds
  the source code only. The connector is found by name in a registry
  (`register_connector`). It runs in a thread, so the heartbeat of the job
  goes on. A connector error fails the job with the kind of error only. A
  source without mapping gets the connector's default mapping (a change set
  of origin `job`). `complete` adds the job `recon.run` as for any run.
- **Schedules are rows.** The setting `schedule` of a connector source
  keeps one row `recon_collect_<code>` of `jobs.job_schedule` (a trigger on
  `recon.source_config`). The Jobs page turns it off and runs it now.
- **Secrets by name.** `source_config.secret_name` names the secret; the
  worker reads `CAIRN_SECRET_<NAME>` or the file `<name>` in
  `CAIRN_SECRETS_DIR` (default `/var/run/secrets/cairn`).
- **People and teams through the party module.** `party.sync_parties(rows)`
  is published by the party module: a set-based upsert that runs as the
  caller, so the party triggers check and keep history. It matches by
  external id, then a person by username, never by name; it deactivates,
  never deletes; it never writes the Keycloak subject. When a rule refuses
  one row, the same call does the batch again one row at a time, and each
  refused row says why. recon sends records of the types `person`, `team`
  and `membership` to it in batches (`recon.sync_party_batch`), after the
  safety stop, before the batches of items, and never writes the party
  tables itself. Claims are not used for people: the directory is the one
  source of the fields it gives.
- **Missing people.** The missing step of the source decides as for items
  (grace, policy, safety stop): a missing person or team is deactivated, a
  missing membership removed; the policy `nothing` leaves them.
- **Owner question 7, the recommended answer.** A source keeps the
  `importer` role. With the check of writes on, a change of the members of
  a team that holds a grant is a record error; an administrator applies it
  by hand.

## Consequences

- People records use the party field names (`name`, `username`, `email`,
  `external_id`, `manager`, `organization`, `active`; `team`, `person`,
  `role` for a membership). A mapping of these fields can come with the LDAP
  connector.
- A run counts people apart (`party_created`, `party_updated`, ...). Its
  `unchanged` count still includes the people records it did not touch.
- A manager not known yet (later in the list) is set by the next run; the
  record keeps a message until then.
- `source.connector` still allows only `ldap`, `vcenter` and `openshift`.
  Until step 10, no connector is registered: a job of such a source fails
  with "this worker has no connector named ...".
- Each push call opens a change set; a run with nothing to sync opens none
  for people.
- Undo: see migration 0040.
