# ADR 0029: Reconciliation: mapping, identification and the plan

- Status: proposed
- Date: 2026-12-09

## Context

Step 2 of phase 4 (roadmap 4.1, part 2). A run of a source is `loaded`
(ADR 0028). Now Cairn must read its records: turn each one into the fields
of an item (mapping), find the item it is about (identification), and say
what it would change (the plan). Nothing is written to items yet: step 4
applies the plan. Wrong matches are the worst failure of this phase, so the
rules must be few, visible and in a clear order.

Facts that shape the choices:

- No new SECURITY DEFINER function may be added (the tests hold exact lists).
- Row level security (ADR 0017) decides what a caller reads. A source must
  not match an item it cannot read.
- Jobs run in the worker, with no request and no caller (ADR 0010).
- Identifiers are normalized by kind (ADR 0024).

## Decision

- **Four tables in `recon`** (migration 0033):
  - `source_mapping`: one row per record type and field of the item
    (`class`, `name`, `lifecycle`, `organization`, `attr:<code>`,
    `identifier:<kind>`). A row takes one field of the record (a dotted
    path) and one small transform: `none`, `trim`, `lower`, `upper`, `map`
    (a value table with `*` as the default) or `const` (a fixed value). The
    `name` row says the class of the record type and whether the source may
    create items. The language stays this small; anything else is done by
    the sender or a connector.
  - **The identity mapping**: a record type without rows already uses
    Cairn's field names (`class`, `name`, `lifecycle`, `organization`,
    `attrs`, `identifiers`). This keeps simple push clients simple. Such a
    type creates no items: a new source must not fill the CMDB by
    mistake. To let it create items, an administrator saves one row
    `identity` for the type (no field of the record, no transform) with
    `may_create`; it must be the only row of its type.
  - `org_rule`: owner rules of a source, in order. A field of the record
    `equals` a value, starts with a `prefix`, or names an organization
    (`org_path`: its name or path). Each rule says whether an item that
    exists keeps its owner (`keep`, the default) or moves (`move`).
  - `ident_rule`: the identification rules, by class and priority. A rule
    names identifier kinds (and `name`, which means class and name) and a
    scope: `global` (all items) or `organization` (items of the owner the
    record gets). The rules of the nearest class with rules hold, as for
    lifecycle rules. Seed: hosts by serial number (global), SMBIOS UUID
    (global), host name (organization); every other class by cloud resource
    id (global), external key (organization), class and name
    (organization). MAC addresses have no rule: they are not reliable.
  - `run_item`: the work table of a run, one row per record the run acts on.
    A daily job (`recon_cleanup_items`) deletes the rows of runs that ended
    more than 30 days ago.
- **The owner of a new item**: the first owner rule that fits, else the
  organization the record names, else the source's own organization.
- **Matching, in order**: a person's decision, then the item the record was
  linked to before (sticky) while it is live, then the rules by priority.
  The first rule for which the record has every kind and at least one item
  matches decides: one item is a match, several are `ambiguous`. A matched
  item of another class branch is a `conflict`. Two records on one item are
  both ambiguous, unless a person linked one. The engine never merges items
  and never changes a class.
- **The plan**: each record gets an action (`create`, `update`,
  `unchanged`, `review`, `error`, `skip`) and the changes it would make. A
  record without an item is created only when the mapping lets the source
  create items, or a person said so. The class rights and the write scope of
  the source are checked as for the CSV import: a refused record is an
  error in the plan.
- **The job `recon.run`.** `complete_run` adds the job in the same statement
  that loads the run. The job runs three SQL functions, each one call in its
  own transaction: `prepare_run` (maps the records that need work),
  `match_run`, `plan_run`. The run goes `loaded` → `matching` → `planned`. A
  rights or data error (CMD01, CMD03, 42501) fails the run with a message;
  any other error is raised again, so the job is retried.
- **As whom the job reads.** Each transaction starts with
  `rights.set_caller(roles, subject)` with the roles and subject the run
  copied from its source at open (ADR 0028). A new helper,
  `JobContext.transaction(name, setup_sql, params)` in `cairn.jobs`, opens a
  transaction with such a set-up statement, as a request does. So the
  source sees only the items it may read, without a definer function. No
  change set is opened: nothing is written to items.
- **The jobs grant.** `cairn_scoped` gets `usage` on schema `jobs` and
  `insert (kind, payload, created_by)` on `jobs.job` (and the sequence), so
  `complete_run` can add the job in the caller's statement. It still has no
  `select` on any `jobs` table. `jobs.job` gets row level security: a
  policy lets `cairn_scoped` insert only jobs of kind `recon.run`, and
  reads nothing (`using (false)`); it has no update or delete. The worker
  owns the table, so no policy applies to it.
- **What the records keep.** The plan writes the status, the item (the
  link the next run starts from), the rule that matched and the candidates
  to `recon.source_record`, also before step 4. A person's decision
  (`POST /sync-review/{record_id}/decide`: `link`, `create`, `ignore`,
  `clear`) is kept on the record and followed by the next run. `link`
  needs write access to the organization of the item too. `create` holds
  only while the record has no item; once its new item exists, the record
  is linked to it. `clear` or `ignore` after a `link` drops that link.
- **A record is processed again** when it is new or changed in the run, its
  mapping changed, it is not settled (new, error, unmatched, ambiguous,
  conflict), it has a new decision, its item is gone, or the last run that
  processed it was never applied (cancelled or failed): its planned change
  is not lost. Other records are counted as `unchanged`.
- **Two records on one item.** A record of the run whose item is also the
  item of another record of the same source is `ambiguous`: the other record
  may be in the run, or linked to the item by an earlier run and still sent.
  A record a person linked stays matched.
- **API.** `GET/PUT /sources/{code}/mapping` (with a version: 409 when
  someone saved in between), `GET/PUT /sources/{code}/owner-rules`,
  `GET /identification-rules`, `PUT /identification-rules/{code}`,
  `GET /sync-runs/items?run_id=`, `GET /sync-review`,
  `POST /sync-review/{record_id}/decide`. Ids of GET calls go in the query
  string (the leak suite knows only some path names). Only administrators
  change mappings and rules; every change is in the history of the source
  (identification rules: in `config_history` without a source). Every role
  reads them.

## Consequences

- A `planned` run blocks the next run of the source, as a `loaded` run did,
  until step 4 applies it or someone cancels it. `abort_run` now also
  cancels a run that is `matching` or `planned`. Until step 4 exists, a
  source that sends often must cancel its planned run before the next one.
- The link of a record is written at plan time. A record whose `update`
  was planned but never applied (the run was cancelled or failed) is taken
  again by the next run, because its last run is not applied. Step 4 marks a
  run `done` when it is applied.
- An owner rule names an organization by id. A reader who may not read it
  sees the rule without the name.
- A mapping saved while a run is planned does not change that plan; the next
  run maps every record of the type again.
- The plan of 100,000 records takes about 20 seconds on the large seed
  (prepare 9 s, match 3 s, plan 8 s on a laptop, PostgreSQL 16). The plans
  are in [data access](../data-access.md).
