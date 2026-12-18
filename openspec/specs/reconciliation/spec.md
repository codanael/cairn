# reconciliation Specification

## Purpose

Reconciliation: data from existing tools comes in as runs of sources, is matched to items, kept as claims per source, and applied by winner rules, with a safety stop for missing items.

## Requirements

### Requirement: Push API

A source's client SHALL open a run (`POST /sources/{code}/runs`), send its records in batches of at most 5,000
(`POST /sources/{code}/runs/{run_id}/records`) and complete the run with the counts by type it sent
(`POST /sources/{code}/runs/{run_id}/complete`). A record SHALL be stored once per source, type and key, as its latest
state from runs that completed; a run that fails or is cancelled while open SHALL not change it. A batch sent twice
SHALL change nothing, and `complete` sent again after a success SHALL return the run. A run SHALL take records only
while it is open. One run per source SHALL be open or loaded at a time (422 for a second, also at the same time). A
batch body over 10 MiB SHALL get 413, also when it is chunked.

#### Scenario: AC1 two batches, sent twice

- **WHEN** a machine client opens a run, sends 2 batches, sends the first again and completes with the right counts
- **THEN** each record is stored once, the repeated batch writes nothing, and the run is `loaded` with the counts it
  received; in the next run a changed record moves `last_changed_run` and an unchanged one does not

### Requirement: Counts are checked

When the counts given to `complete` differ from the records that arrived, the run SHALL become `failed` with a message
that names the types, and the API SHALL answer 409.

#### Scenario: AC2 wrong counts

- **WHEN** a client sends 2 records of type `person` and completes with 3
- **THEN** the answer is 409 "person: 3 sent, 2 arrived", the run is `failed`, the latest state of the records does
  not change, and a new run may be opened

#### Scenario: AC7 a loaded run blocks the next one

- **WHEN** a run is `loaded` and the client opens another run
- **THEN** the answer is 422 and names the loaded run; after the loaded run is cancelled, a new run opens

### Requirement: Who may send

Only an administrator, or a caller with the role `importer` whose token subject is the source's subject, SHALL send
the records of a source (403 otherwise). The caller SHALL also need write access to the source's organization while
the check of writes is on. A source that is off, or the `manual` source, SHALL open no run (422).

#### Scenario: AC3 another subject

- **WHEN** a machine client with another subject, or a product owner, opens a run or sends a batch
- **THEN** the answer is 403

### Requirement: Sources are changed by administrators

Only an administrator SHALL add or change a source (403 otherwise). Every change of a source and of its settings SHALL
be in `GET /sources/{code}/history` with who and why. The code and the kind SHALL never change; the owner organization
SHALL be active and SHALL not change while a run of the source is open or loaded; the roles SHALL not include `admin`;
the settings SHALL hold no password, token or secret (by key name, and no URL with a password); a change of the
settings alone SHALL move the source's `row_version`. Every role SHALL read the sources; only
administrators SHALL read the settings and the history.

#### Scenario: AC4 administrators and history

- **WHEN** an importer and a product owner try to add a source, then an administrator adds and changes it
- **THEN** the first two get 403, and the history lists the additions and the changes with the actor and the reason

### Requirement: Read scope of runs and records

With reading by organization on, a caller SHALL see the runs and records only of the sources whose organization they
may write, and SHALL see the organization of a source only when they may read it.

#### Scenario: AC5 another unit (Read scope of runs and records)

- **WHEN** unit B sends a run, and a user of unit A lists the sources and the runs
- **THEN** unit A sees the source of unit B without its organization, and none of its runs or records

### Requirement: Database guards

Every table of `recon` SHALL have row level security; every table that `cairn_scoped` may read SHALL have a policy; no
function of `recon` SHALL be SECURITY DEFINER. One `manual` source SHALL exist.

#### Scenario: AC6 guards

- **WHEN** the migrations have run
- **THEN** the catalog shows row level security and policies on every table, no definer function, and one `manual`
  source

### Requirement: A complete run is planned as its source

When a run is complete, the job `recon.run` SHALL map, match and plan its records with the subject and roles of the
run, and the run SHALL end `planned` with its counts by action. Nothing SHALL be written to items. A rights or data
error SHALL fail the run with a message. A `planned` run SHALL block the next run of the source until it is cancelled
(or applied, step 4).

#### Scenario: Planned, nothing written

- **WHEN** a client completes a run of 4 records
- **THEN** the job runs once, the run is `planned` with counts of create, update and unchanged, and the history of
  items does not change

### Requirement: Mapping

An administrator SHALL set the mapping of a source: per record type, one row per field of the item (class, name,
lifecycle, organization, `attr:<code>`, `identifier:<kind>`) from one field of the record with one transform (none,
trim, lower, upper, a value table, a fixed value). A record type without rows, or with only an `identity` row, SHALL
use Cairn's own field names. A source SHALL create items only when the `name` row or the `identity` row allows it: a
record type without rows SHALL NOT create items. A save with an old version SHALL get 409. Every change
SHALL be in the history of the source; other roles SHALL read the mapping and get 403 on a change.

#### Scenario: No mapping creates nothing

- **WHEN** a source without mapping rows sends a record that matches no item
- **THEN** the record is `unmatched` and nothing is planned; with an `identity` row that allows creating, it is planned
  as `create`

#### Scenario: A value of the wrong type

- **WHEN** a record maps the text "four" to the attribute CPU count
- **THEN** the record's action is `error` and its message names the attribute

### Requirement: Identification

A record SHALL find its item, in order, by a person's decision, by the item of the run before while it is live
(sticky), then by the identification rules of the nearest class with rules, by priority. The first rule for which the
record has every kind and at least one item matches SHALL decide; a rule with scope `organization` SHALL look only at
items of the owner organization the record gets. The seed SHALL match hosts by serial number, SMBIOS UUID, then host
name in the organization, and every other class by cloud resource id, external key, then class and name in the
organization.

#### Scenario: AC1 serial number, host name in the organization, sticky

- **WHEN** one record has the serial number of an item, another the host name of items in two organizations, and the
  next run sends the first without its serial number
- **THEN** the first matches by serial number, the second matches the item of its own organization, and on the next
  run the first keeps its item (`sticky`)

#### Scenario: AC2 two candidates

- **WHEN** a record matches two items, or two records match one item
- **THEN** they are `ambiguous`, nothing is planned for them, and they wait in the review queue with their candidates

#### Scenario: Two records on one item over two runs

- **WHEN** a record of the source is linked to an item by an earlier run, and a new record of the same source matches
  the same item
- **THEN** the new record is `ambiguous`

#### Scenario: A plan that was never applied

- **WHEN** a run plans an update of a record and is cancelled, and the next run sends the same record unchanged
- **THEN** the next run plans the update again

#### Scenario: AC3 class conflict

- **WHEN** a record of class `application` matches an item of class `server`
- **THEN** the record is a `conflict` and waits in the review queue

### Requirement: Owner of a new item

The owner organization of a new item SHALL be the one of the first owner rule of the source that fits the record, else
the organization the record names, else the source's own. An item that exists SHALL keep its owner unless the rule
says `move`.

#### Scenario: AC4 owner from a rule

- **WHEN** a rule gives "Retail" to records whose folder starts with "retail/"
- **THEN** a new item of such a record is planned in Retail, another new item in the source's organization, and an
  existing item keeps its owner

### Requirement: Isolation

A run SHALL not match an item its source cannot read. The plan and the review queue SHALL be read only by those who
may write the source's organization, and an item or organization the reader cannot read SHALL not be named.

#### Scenario: AC5 a scoped source

- **WHEN** reading is by organization and an item of another organization has the record's serial number
- **THEN** the record does not match it, and a user of another unit reads no plan and no record of the source

### Requirement: Review queue

`GET /sync-review` SHALL list the records that wait for a person (ambiguous, conflict, unmatched), oldest first. An
administrator, or an importer who may write the source's organization, SHALL decide with
`POST /sync-review/{record_id}/decide`: link to a live item, create a new item, ignore, or clear. To link, the person
SHALL also have write access to the organization of the item. The next run SHALL follow the decision; `create` SHALL
hold only while the record has no item, and `clear` or `ignore` after `link` SHALL drop the link.

#### Scenario: A person links a record

- **WHEN** a person links an ambiguous record to one of its candidates
- **THEN** the next run matches it to that item by `decision`, and the record leaves the queue

### Requirement: Scale

Prepare, match and plan of 100,000 records on the large seed SHALL each finish within the time limit of the test.

#### Scenario: 100,000 records

- **WHEN** a run of 100,000 generated records is planned
- **THEN** each step takes less than 30 seconds

### Requirement: Claims and the winner

Cairn SHALL keep what each source says about each field of each item (name, lifecycle, organization, criticality,
product model, operating system, `attr:<code>`) as a claim, with when it was given. The winner SHALL be computed from
the claims and the rules, never stored: the lowest priority, then the newest claim, then the source code. The priority
of a source for a field of an item SHALL be the rule on the nearest class for that field, else the rule on the nearest
class for every field (`*`), else the priority of the source.

#### Scenario: AC4 the same winner on every call

- **WHEN** two sources with the same priority claim a field at the same time, and the explain data is read five times
- **THEN** every answer is the same and the source whose code comes first wins; when one claim is newer, it wins

### Requirement: An edit by hand is a manual claim

A write of an item whose change set has the origin `ui`, `api` or `csv` SHALL give each field it changed a claim of the
source `manual` with the new value and the actor, and no other field; a new item SHALL get one for each field that
has a value. A write with the origin `sync` or `job` SHALL write none. A write that changes no field SHALL write none.

#### Scenario: AC1 a PATCH claims the changed fields only

- **WHEN** a person changes the name, an attribute and the criticality of an item
- **THEN** those three fields have a manual claim with that person as actor, and the claims of the other fields keep
  their actor and time

#### Scenario: A CSV import is an edit by hand

- **WHEN** a person imports a CSV file that creates an item
- **THEN** its fields have manual claims with the person as actor, written in a change set of origin `csv`

### Requirement: A field a source manages

When a source that claims a field of an item ranks before `manual` for that field, a change of that field by hand
SHALL be refused (422) and nothing SHALL change. Other fields of the item, and the same field of an item the source
does not claim, SHALL stay free.

#### Scenario: AC3 refused

- **WHEN** a rule puts vCenter before edits by hand for the CPU count of servers, vCenter claims the CPU count of a
  server, and a person changes it
- **THEN** the answer is 422 and says which source manages the field

#### Scenario: A CSV row that changes a managed field

- **WHEN** a person previews a CSV file where one row changes a field a source manages
- **THEN** that row is an error with its line and the source, the other rows are fine, and the apply answers 422 and
  changes nothing

### Requirement: Unlock

`DELETE /cis/{ci_id}/claims/{attr}` SHALL remove the manual claim of the field and, in the same statement, write the
value of the next winner to the item when it differs, as the caller (class right `update`, write scope). That write
SHALL get no manual claim. Without another claim the item SHALL keep its value. A field without a manual claim SHALL
answer 404. When the next winner is a claim whose value is hidden from the caller (written while the item belonged to
an organization they may not read), the unlock SHALL answer 403, say nothing of that value, and change nothing.

#### Scenario: AC2 the next winner

- **WHEN** a person set the CPU count to 8, vCenter claims 16, and the person unlocks the field
- **THEN** the item has 16, one new version by the person who unlocked, and the field has no manual claim

#### Scenario: A hidden claim would win

- **WHEN** an item moved from unit B to unit A, a claim written while it was in unit B would be the next winner, and a
  user of unit A unlocks the field
- **THEN** the answer is 403 and the item and its manual claim do not change

### Requirement: Which source wins rules

Every role SHALL read the rules; only administrators SHALL replace them (403 for others). An unknown class, attribute
or source SHALL answer 422. Every real change SHALL be in the history of the configuration.

#### Scenario: Only administrators

- **WHEN** an importer saves the rules
- **THEN** the answer is 403; an administrator's save is kept, and saving the same rules again writes no history

### Requirement: Explain data and tenancy

`GET /cis/{ci_id}/sources` SHALL give, for each field, the value of the item, the winner, every claim with its priority
and why it lost, who set it by hand, and the records of the sources linked to the item that the caller may read. A
caller SHALL read the claims of the items they may read only (404 otherwise); the value, time and actor of a claim
written while the item belonged to an organization the caller may not read SHALL be hidden.

#### Scenario: AC5 another unit (Explain data and tenancy)

- **WHEN** a user of unit A reads the sources of an item of unit B, and of an item that moved from unit B to unit A
- **THEN** the first answers 404, and the second shows no name, id or actor of unit B

### Requirement: Items written before phase 4

The migration SHALL give a manual claim to each field whose last change in the history came from a person (origin
`ui`, `api`, `csv`), with that change's actor; other fields SHALL have no claim. A change set without an origin
(older than migration 0010) SHALL count as made by a person, unless its actor is Cairn itself (`cairn`, `cairn-*`).

#### Scenario: The backfill

- **WHEN** an item was created by a person, then a sync changed its name
- **THEN** after the migration its lifecycle, organization and attributes have manual claims, and its name has none

### Requirement: Cost

The cost the claims add to a write of an item SHALL be measured on the large seed and written in ADR 0030.

#### Scenario: AC6 measured

- **WHEN** 100 items are changed one by one and 2,000 in one statement (by a person, then by a sync), with the claim
  triggers on and off
- **THEN** one write costs less than 20 ms more and the 2,000 items take less than 10 seconds, also for a sync

### Requirement: A run applies its plan

After the plan, the job SHALL write the plan in batches: it SHALL create the new items, change the items whose winning
values changed, add the identifiers of the records and the relationships they give, and keep the claims of the source.
Each batch SHALL be one change set with the origin `sync`, the actor `source:<code>` and the run, and SHALL lock the
items it writes (`select ... for update`) before it writes them.

#### Scenario: AC1 a first run creates items, identifiers and relationships

- **WHEN** a source pushes records for new servers with a relationship between them and the run is approved
- **THEN** the items, their identifiers and the relationship exist, and their history shows the origin `sync`, the
  actor `source:<code>` and the run

#### Scenario: AC2 the same data writes nothing

- **WHEN** the same records are pushed again
- **THEN** the run ends `done` with no new version and no new change set

### Requirement: The winner decides the value

A run SHALL write a field only when the claim of the source wins it. A field set by hand that ranks first SHALL keep
its value, and the record SHALL say which claim wins.

#### Scenario: AC3 a change in the source and a field set by hand

- **WHEN** a value changes in the source and a person has set another field by hand
- **THEN** the first value changes on the item, the field set by hand keeps its value, and the claim data of the item
  shows the claim of the source and the manual claim that wins

### Requirement: Errors of a record

A record the run identity may not write (no class right, no write scope), a lifecycle change the rules refuse, and a
record whose data is wrong SHALL be an error of that record with a message, and the other records SHALL be applied. A
batch that fails on such an error SHALL be done again one record at a time.

#### Scenario: AC4 refused records

- **WHEN** a run holds records of a class the source may not write, and records of an organization outside its write
  scope
- **THEN** those records are errors and nothing is written for them; the other records are applied

#### Scenario: AC5 a refused lifecycle change

- **WHEN** a record asks for a lifecycle change that the lifecycle rules refuse
- **THEN** the record is an error with the reason, and the run ends `done`

### Requirement: An item keeps its organization

A run SHALL change the organization of an item only when a `move` rule allows it.

#### Scenario: AC7 no move without a rule

- **WHEN** a record gives another organization for an existing item, without a `move` rule
- **THEN** the item keeps its organization; with the rule, it moves

### Requirement: A run goes on after a kill

The run SHALL keep its last applied batch and a heartbeat. A job that starts again SHALL go on from the next batch, and
a batch already applied SHALL write nothing. Only one run SHALL apply at a time; another run SHALL wait.

#### Scenario: AC6 a killed job

- **WHEN** the connection of the job is killed during the second batch, and the job runs again
- **THEN** the run ends `done`, every item is written once, and the first batch has one change set only

### Requirement: Approve and cancel

The first run of a source, and every run of a source in review mode, SHALL wait in the state `planned` with the
reason. `POST /sync-runs/approve?run_id=` SHALL start the apply of a planned run; only an administrator SHALL approve
the first run of a source. `POST /sync-runs/cancel?run_id=` SHALL stop a run that is not ended; the batches already
applied stay. Both SHALL need the administrator role, or the importer role with write scope on the organizations of
the source.

#### Scenario: A first run waits for an administrator

- **WHEN** a source pushes its first records
- **THEN** the run is `planned` and says it waits for an approval; an administrator approves it and the plan is
  applied; the next run of the source is applied without an approval

### Requirement: First load

A first load of 100,000 records SHALL be applied within the limit of the test.

#### Scenario: AC8 100,000 records

- **WHEN** a source pushes 100,000 new records and the run is approved
- **THEN** the run ends `done` with 100,000 items created within the limit

### Requirement: The raw records of an item only for those who may see them

`GET /cis/{ci_id}/sources` SHALL list the records of the sources linked to the item that the caller may read. It SHALL
give the raw payload of a record only when the caller may see the records of its source: a trusted caller, or a caller
with a role that may write who may write in the organization of the source. Otherwise the payload SHALL be null.

#### Scenario: A reader sees the record but not its payload

- **WHEN** a user whose roles only read opens the sources of an item that a source has a record of
- **THEN** the record is listed with its source, key and state, its payload is null, and `may_unlock` is false

#### Scenario: The payload follows the write scope

- **WHEN** the check of writes is on, and a writer of unit A reads an item that has records of a source of unit A and
  of a source of unit B
- **THEN** the payload of the first record is given and the payload of the second is null; with reading by
  organization on, the second record is not listed

#### Scenario: A reader may not unlock

- **WHEN** a user whose roles only read unlocks a field set by hand
- **THEN** the answer is 403 and the field stays set by hand

### Requirement: Missing records follow the policy after a grace

Only a full run SHALL count a record of its types that it did not send as missing. When a record has been missing for
`missing_grace_runs` full runs, the run SHALL remove the claims of the source on its item, and each field SHALL take
the winner of the claims left. When a sync created the item and no other source still sees it, the policy of the
source SHALL apply: `nothing`, `mark` (default: the record is `gone`), `retire` (through the lifecycle rules) or
`delete` (soft delete). `retire` and `delete` SHALL need the rights of the source on the class.

#### Scenario: AC1 one missing run changes nothing, then the policy applies

- **WHEN** a source with the policy `retire` and a grace of 2 runs sends a full run without a record, and then a
  second one
- **THEN** after the first run the item is unchanged, and after the second the item is `retired` and the record is
  `gone`

#### Scenario: AC2 a partial run marks nothing missing

- **WHEN** a source sends a run that is not full without a record
- **THEN** the record is not counted missing and its item keeps its claims

#### Scenario: AC3 an item another source sees only loses claims

- **WHEN** a record is missing past the grace and its item was made by a person, or another source still sees it
- **THEN** the item loses the claims of this source and keeps its lifecycle, and its fields take the next winner

### Requirement: The safety stop

Before any write, a run SHALL wait for a person in the state `planned`, with every reason in `stop_reason`, when it is
the first run of its source, its mode is `review`, it has no record, its missing records are more than
`stop_missing_pct` of the live records, its creates or updates are more than `stop_create_pct` or `stop_update_pct` of
the records known before it, or it is a full run with fewer records than `stop_min_records_pct` of the last full run
applied. An administrator, or an importer with write access to the organization of the source, SHALL be able to
approve it; it is then planned again and applied without the stop.

#### Scenario: AC4 eleven percent missing with a limit of ten

- **WHEN** a full run misses 11% of the records of a source with a limit of 10%
- **THEN** the run waits in `planned` with the reason, and nothing is written; after approval it is applied

#### Scenario: AC5 a run with zero records

- **WHEN** a source sends a full run with no record
- **THEN** the run waits in `planned` and nothing is written

### Requirement: Stale records and silent sources

For a source with `stale_after_hours`, a record not seen for that time SHALL count as missing only inside a run of
that source that is applied. A daily job SHALL note a source with no successful run for that time (24 hours when not
set) as silent, and SHALL change no item.

#### Scenario: AC6 a source with no run for a week

- **WHEN** a source has no run for a week and the daily check runs
- **THEN** the source shows "no successful run since" and no item is retired or changed

### Requirement: Seen again

A record sent again after its claims were dropped SHALL get its claims back. When the sync deleted its item, the item
SHALL be restored as the source. When a person deleted it, the record SHALL become `suppressed` and wait in the review
queue.

#### Scenario: AC7 restore or review

- **WHEN** a record comes back whose item the sync deleted, and another whose item a person deleted
- **THEN** the first item is restored, and the second record is in the review queue with the status `suppressed`

### Requirement: No empty change set

A run that changes nothing SHALL leave no change set of the origin `sync`, also when it only notes that items were
seen again.

#### Scenario: A daily run that changes nothing

- **WHEN** a source sends the same records a day later
- **THEN** `last_seen_at` moves and no new change set of a sync is made

### Requirement: A CSV file is a run of a file source

A person SHALL be able to send a CSV file to a source of the kind `file`. The rows SHALL become the records of a new
run that waits in `open` with a mapping of its own: the mapping saved on the source, else one proposed from the
header, where the columns of the old CSV format (`class`, `name`, `lifecycle`, `organization`, `identifier:<kind>`,
attribute codes) map to their field. The person SHALL be able to change the mapping, plan the run, read the plan, and
approve it. The source `manual-import` SHALL be seeded: its runs write as the person who sent the file, with change
sets of origin `csv`, the person as the actor and `manual` claims, and match rows by class and name.

#### Scenario: AC1 a file in the old format needs no mapping

- **WHEN** a file in the format of the old CSV import is sent to `manual-import`, planned and approved without a
  change to the mapping
- **THEN** the items, their attributes and lifecycle are the same as after the old endpoint, and a second file updates
  the item of the same class and name

#### Scenario: AC2 other column names work after mapping

- **WHEN** a file has the columns `Host` and `CPUs`, and the person maps them to `name` and `cpu_count` with a class
  for every row
- **THEN** the plan creates the items with those values; a field that does not exist is refused when the mapping is
  saved

#### Scenario: AC3 an import stays inside the write scope

- **WHEN** a person who may write only one organization sends a file whose `organization` column names another one,
  or no organization
- **THEN** the rows of the other organization are errors of the plan, the other rows get the person's organization,
  and other people cannot read the run

### Requirement: All or nothing

The approval of a run of a file with at most 20,000 records SHALL be able to ask for `atomic`: every batch SHALL be
written in one transaction, and one refused record SHALL roll back the whole run, which fails with "nothing was
written" while each refused record says why. A plan with errors SHALL never be applied all or nothing. Without
`atomic` the run SHALL be applied in batches, and refused records SHALL be reported.

#### Scenario: AC4 one bad row writes nothing

- **WHEN** a file of three rows, one of which is refused when written, is approved all or nothing
- **THEN** no item is created, the run is `failed`, and the refused row says why; in batches the two other rows are
  written

### Requirement: The old CSV import is unchanged

The endpoints `POST /imports/cis` and `POST /imports/relationships`, their SQL functions and their tests SHALL keep
working as before.

#### Scenario: AC5 the old endpoint answers as before

- **WHEN** a script sends a file to the old endpoint after this change
- **THEN** it gets the same answer and the same items as before

### Requirement: A JSON bundle loads as one run of its source

A bundle SHALL be one JSON object with `source`, optional `full`, `cis` (items in Cairn's own field names with a `key`
and optional `links`) and optional `relationships` (by key). It SHALL load as one run of its source, through `POST
/imports/bundle` (up to 10 MiB) or `python -m cairn.recon.load bundle.json` (any size, in batches through the push
API). Every problem of the bundle SHALL be listed and nothing loaded; a link SHALL name a key of the bundle or an item
by identifier.

#### Scenario: AC1 a bundle with items and links loads through the API and the command line

- **WHEN** a bundle of a server and two virtual machines that run on it is loaded through the API, or with the command
  line in batches of one record
- **THEN** after the run the three items and the two relationships exist, written as the source

#### Scenario: AC2 loading twice changes nothing

- **WHEN** the same bundle is loaded a second time
- **THEN** the run is done, and no item, value, relationship, version or claim changes

#### Scenario: AC3 a link to a key that is not in the bundle is reported

- **WHEN** a bundle has a link to the key `esx-9` that no item of the bundle has
- **THEN** the API answers 422 and the command line exits with 1, each naming the item, the link and the key, and no
  run is opened

### Requirement: A connector is written with the toolkit and runs with both sinks

`cairn.recon.sdk` SHALL use the standard library only. A connector SHALL give a `name`, the record types it sends in
full, a default mapping and `collect(config)`, which yields records. `run_connector` SHALL open a run, send the records
in batches of at most 5,000, complete the run with the counts by type, and abort the run on any error; it SHALL log
counts only, never a payload. `HttpSink` SHALL use the push API with a bearer token and follow no redirect. `DbSink`
SHALL call the same SQL functions from the worker, as the source.

#### Scenario: AC1 a sample connector runs with both sinks

- **WHEN** a sample connector of about 20 lines (hosts and a person) runs with `HttpSink` against the API, and as the
  job `recon.collect` of a connector source with `DbSink`
- **THEN** each run is loaded, planned and applied, the hosts become items and the person a party, written as the
  source with change sets of origin `sync`

#### Scenario: AC2 an error aborts the run

- **WHEN** the connector raises, or Cairn refuses a batch
- **THEN** the run is aborted, and the job error names the kind of error only, never data of the system

#### Scenario: AC3 a connector source runs on a schedule

- **WHEN** a connector source has the setting `schedule` (a cron expression)
- **THEN** one row of `jobs.job_schedule` runs `recon.collect` for it; clearing the setting deletes the row; the
  secret is read by its name from the worker's environment or a mounted file

### Requirement: People and teams sync through the party module

Records of the types `person`, `team` and `membership` SHALL NOT become items. Once the run may apply, they SHALL be
written by `party.sync_parties`, which runs as the caller through the party triggers and history. A person or team
SHALL be matched by external id, then (a person) by username, never by name. A missing person or team SHALL be
deactivated, never deleted; a missing membership removed. The sync SHALL never write the Keycloak subject. A row a rule
refuses SHALL be an error of its record, and the other rows SHALL be written.

#### Scenario: AC4 people records create, update and deactivate people

- **WHEN** a full run sends two people, a team and memberships, then a run where one person changes an email and the
  other is gone
- **THEN** the people and the team are created, the email is updated, the missing person is deactivated and their
  membership removed, each with a version in `party.history` whose change set has the origin `sync` and the actor
  `source:<code>`

#### Scenario: AC5 a team that holds a grant keeps its members

- **WHEN** the check of writes is on and a source adds a member to a team that holds an access grant
- **THEN** the record is an error ("only an administrator can change the members of a team with access grants") and
  the other memberships of the run are written

### Requirement: The OpenShift connector reads a cluster

The connector `openshift` SHALL read one cluster through its API server with the token of a read-only service account,
read by the name of the secret of the source. It SHALL check TLS (with a CA file when set), follow no redirect, read
every list in pages (`limit` and `continue`), and log counts only, never the token or a payload. It SHALL send the
record types `platform`, `node`, `namespace`, `workload` and `image` in full. The key SHALL be the Kubernetes UID, sent
as the identifier `cloud_resource_id`; an image SHALL be keyed by its digest, sent as the identifier `image_digest`.
A namespace SHALL run on the platform, a workload SHALL run on its namespace and use its images, a node SHALL be a
member of the platform.

#### Scenario: AC1 the items of a cluster are created

- **WHEN** the job `recon.collect` of an `openshift` source runs against a fake API server that answers in pages, and
  its first run is approved
- **THEN** the platform, the nodes, the namespaces, the workloads and the images are items, with their identifiers and
  links; a second run changes nothing

#### Scenario: AC2 a namespace label sets the owner organization

- **WHEN** the source has an owner rule on the field `owner` (the namespace label `owner_label`) or on the name prefix
  of the field `namespace`
- **THEN** the namespace and its workloads belong to the organization of the rule; the other items belong to the
  organization of the source

#### Scenario: AC3 two units each see only their namespaces

- **WHEN** the checks of reads and writes are on, and two users have a read grant on one unit each
- **THEN** each user lists only the namespaces and workloads of their unit

#### Scenario: AC4 the token goes only to the API server

- **WHEN** the API server answers with a redirect, or its certificate is not signed by the CA file
- **THEN** the collect fails, no call goes to the other address, and no error or log holds the token

### Requirement: A run shows its errors and its change sets

`GET /sync-runs/items?run_id=&errors=true` SHALL return only the records of the run with an error (refused by the
plan or by the apply step, or with a message). `GET /sync-runs/change-sets?run_id=` SHALL return the change sets the
run wrote, one per batch, with who, when, the kind of the batch, and the items the batch created, updated, retired or
deleted that the caller may read (their number and the first 20). Both SHALL answer 404 for a run the caller may not
read.

#### Scenario: AC1 a run with creates and an error

- **WHEN** the first run of a source sends two new hosts and one record of an unknown class, waits for approval, and
  is approved and applied
- **THEN** the error filter returns the one record with its message, and the change set of the write batch lists the
  two created items

#### Scenario: AC2 a unit user sees only the runs they may read

- **WHEN** reading by organization is on, and a unit user lists runs, reads the records or the change sets of a run
  of another unit
- **THEN** the list holds only the runs of sources whose organization they may write, and the other calls answer 404

### Requirement: The review queue hides the payload from those who may not read the records

A record of `GET /sync-review` SHALL have its payload only when the caller may read the records of its source
(`recon.may_read_payload`: a role that may write, with write access to the organization of the source); else the
payload SHALL be null.

#### Scenario: AC3 a role that only reads

- **WHEN** a user with a role that only reads, and a write grant on the source's organization, reads the review queue
- **THEN** the record is listed with a null payload; an administrator and a product owner with the grant read it

### Requirement: Files left in the import by hand expire

The daily job `recon.expire_uploads` SHALL cancel a run of the import by hand still open, loaded or planned 24 hours
after it started. Its staged rows SHALL be deleted and its records closed, so that they no longer count as a source
that sees an item. It SHALL write no item.

#### Scenario: AC4 a file not imported within a day

- **WHEN** a planned file and an open file were sent 25 hours ago, and another file 1 minute ago, and the job runs
- **THEN** the two old runs are cancelled with a message, their records are closed, and the recent run is unchanged

### Requirement: Sources and their mapping

A scoped caller (reading by organization on) who is not an administrator SHALL get 403 "only an administrator" when
they add or change a source. The job `recon.collect` SHALL write the default mapping of a connector only when the
source has no mapping once its row is locked.

#### Scenario: AC5 a scoped importer changes a source

- **WHEN** a scoped importer sends `PATCH /sources/{code}` or `POST /sources`
- **THEN** the answer is 403 and the source does not change

#### Scenario: AC6 a mapping saved meanwhile

- **WHEN** an administrator saves a mapping while the job writes the default mapping
- **THEN** the job waits for the lock and keeps the administrator's mapping

### Requirement: The LDAP connector reads people and teams of a directory

The connector `ldap` SHALL read one directory (OpenLDAP or Active Directory) with `ldaps://` or StartTLS, and SHALL
check TLS (the CA file when set, else the CA certificates of the system, and the host name). It SHALL bind with the
password read by the name of the secret of the source, read every search in pages, and follow no referral. It SHALL
send the record types `person`, `team` and `membership` in full, keyed by `entryUUID` or `objectGUID`, in the field
names of the party module, which writes them (`party.sync_parties`). It SHALL send no membership of a disabled Active
Directory account. It SHALL log counts only: no name, user name, email address, DN or password in a log, a span, a job
result or an error text.

#### Scenario: AC1 people, teams and memberships are created

- **WHEN** the job `recon.collect` of an `ldap` source runs against a test directory, and its first run is approved
- **THEN** the people (with their manager), the teams and the memberships exist in the party module, with history of
  origin `sync` and the actor of the source

#### Scenario: AC2 a person removed from the directory is deactivated after the grace

- **WHEN** a person is no longer in the directory, for as many runs as the grace of the source
- **THEN** the person is deactivated, never deleted, and their memberships are removed; before the end of the grace
  nothing changes

#### Scenario: AC3 a team that holds a grant keeps its members

- **WHEN** the check of writes is on and the directory adds a member to a team that holds an access grant
- **THEN** that membership is not written and its record is an error that says only an administrator can change the
  members of such a team; other memberships are written

#### Scenario: AC4 no personal data in logs, spans or job results

- **WHEN** the runs of AC1 and AC2 are done, and a run fails on a wrong password
- **THEN** no log, span, job result or job error holds a name, a user name, an email address, a DN or the password

#### Scenario: AC5 TLS is checked

- **WHEN** the certificate of the directory is not signed by the CA file, or does not name the host, with `ldaps://`
  or StartTLS
- **THEN** the collect fails before the bind, and the password is not sent

#### Scenario: AC6 a disabled account is in no team

- **WHEN** a group of Active Directory has an active and a disabled account as members
- **THEN** the disabled person is sent as inactive, only the active person has a membership, and the run has no error

### Requirement: The vCenter connector reads clusters, hosts and VMs

The connector `vcenter` SHALL read one vCenter with the user of the setting `username` and the password read by the
name of the secret of the source, over HTTPS with TLS checked (the CA file when set, else the CA certificates of the
system, and the host name). It SHALL read the inventory with the property collector in pages and send the record types
`cluster`, `host` and `vm` in full, keyed by the managed object id. A VM SHALL give its instance UUID as
`cloud_resource_id`, its BIOS UUID as `smbios_uuid`, its guest host name as `hostname` and its MAC addresses as
`mac_address`; a host its BIOS UUID, serial number and host name. A VM SHALL run on its host; a host SHALL be a member
of its cluster. It SHALL log counts only.

#### Scenario: AC1 the items of vcsim are created

- **WHEN** the job `recon.collect` of a `vcenter` source runs against vcsim and its first run is approved
- **THEN** clusters, hosts and VMs are items with their identifiers, `runs_on` and `member_of` links

#### Scenario: AC2 a moved VM changes its link

- **WHEN** a VM moves to another host in vcsim and the next run is applied
- **THEN** the VM runs on the new host, and no longer on the old one

#### Scenario: AC3 a removed VM follows the missing policy

- **WHEN** a VM is removed in vcsim and the grace of the source is over
- **THEN** the policy of the source applies to its item (for example `retire`)

#### Scenario: AC4 a VM made by hand is matched, not doubled

- **WHEN** a person made a VM item with the BIOS UUID of a VM of vcsim before the first run
- **THEN** the run updates that item and creates no other; with the template rules, vCenter's CPU count replaces the
  one typed by hand

#### Scenario: AC5 owner rules by tag, resource pool and folder

- **WHEN** the source has owner rules on `tags.<category>`, `resource_pool` and `folder`
- **THEN** new VMs belong to the organization of the first rule that fits

#### Scenario: AC6 TLS is checked

- **WHEN** the certificate of vCenter is not signed by the CA file, or does not name the host
- **THEN** the collect fails before the sign-in

### Requirement: Links from a record to an item

Cairn SHALL keep links between a record of a source and an item, with a
role from the list `record_link_role`, how the link was made, who made it
and when. A record SHALL link to several items. A person SHALL link
records by hand, unlink them, and mark a link wrong, which keeps a
refusal; a new link by hand SHALL remove the refusal. Every change of a
link or a refusal SHALL have a version with its change set.

#### Scenario: AC1 link, search, unlink

- **WHEN** a person links a repository record to two components, searches
  the source, ignores another record and unlinks a link as wrong
- **THEN** both links are listed with their role, the search marks the
  record as linked to both, the records to link leave out the linked and
  the ignored records, the refusal is listed, and the history has the
  versions with the reason

#### Scenario: AC2 an application

- **WHEN** a component of an application and an instance of that
  component have links
- **THEN** the links of the application list both, each with its item

### Requirement: Rights and tenancy of links

Linking, unlinking and refusing SHALL need the right to change the item
(class right `update`, write access to its organization) and, to link, a
record the caller reads (CMD03 or CMD01, checked by triggers). A link
SHALL be visible when its item is; its record only to those who read the
records of its source; a search SHALL never name an item the caller may
not read.

#### Scenario: AC3 several units

- **WHEN** an administrator links a record of the IT source to a shared
  component, and a unit reads that component
- **THEN** the unit sees the link and its key but not the record, cannot
  unlink it (403), cannot link a record of the IT source (422), links a
  record of its own source to its own instance, and another unit sees
  none of it (404)

#### Scenario: AC4 direct writes

- **WHEN** a link is written in SQL without a change set, or with a forged
  key, or its item is changed
- **THEN** the write without a change set is refused, the key is the
  record's, and the change of item is refused

#### Scenario: AC5 many records

- **WHEN** a source has 5,000 records
- **THEN** a search and the first page of records to link answer within
  5 seconds

### Requirement: The runs that need action

`GET /sync-runs` SHALL accept `needs_action=true`, which SHALL keep only the
runs that wait for approval (held by the safety stop or not) and the failed
runs that are the newest run of their source. For a file import (the import
by hand, where each person sees only their own runs), the newest run SHALL
be the newest import of the same person, so each person's last import
decides for them and the answer does not depend on who reads. Another filter
given with it SHALL hold too.

#### Scenario: AC3 a failure needs action until the source runs again

- **WHEN** the newest run of a source failed
- **THEN** `GET /sync-runs?needs_action=true` lists it, and not an older
  failed run of that source
- **AND** once a newer run of that source is done, the failure is no
  longer listed

#### Scenario: AC8 each person's last import decides for them

- **WHEN** a person's file import failed and another person imports a file
  after it
- **THEN** the failed import still needs action, for that person and for an
  administrator
- **AND** once the same person imports again and it is done, it is no
  longer listed
