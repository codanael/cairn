# Data model principles

Cairn's data model comes from a study of open-source CMDBs (iTop, NetBox,
Nautobot, GLPI, Ralph, CMDBuild, i-doit) and of standards and commercial
models (DMTF CIM, ServiceNow CSDM and its identification and reconciliation
engine, ITIL). The reference DDL is in
[research/schema/starter_schema.sql](research/schema/starter_schema.sql),
with sample data in
[research/schema/demo_seed.sql](research/schema/demo_seed.sql). It was
loaded and checked on PostgreSQL 16. It is a reference, not a migration:
real migrations target PostgreSQL 18 and are written as features land. Use
PostgreSQL 18 features where the reference notes them (`uuidv7()`,
temporal `WITHOUT OVERLAPS` keys).

## Principles

1. **The metamodel is data.** CI classes, their attributes, lifecycle states
   and relationship types live in tables (`ci_class`, `attr_def`,
   `lifecycle_state`, `rel_type`, `rel_rule`), not in code. Adding a class is
   an insert, not a migration. Classes form a tree (`ltree` path) and
   attributes are inherited down it. Abstract classes cannot be instantiated.
2. **One supertable for all CIs.** Every CI is a row in `ci`, whatever its
   class. Common fields are real columns (name, class, location, owner,
   lifecycle). Class-specific attributes go in a JSONB `attrs` column,
   validated against `attr_def`. Hot attributes get expression indexes.
3. **The model is not the instance.** Product models (manufacturer, model,
   end-of-life date) live in `product_model`; a CI points to its model.
4. **Relationships are typed, directed edges.** One `ci_rel` table. Each
   `rel_type` says which way impact flows (`depends_on`, `runs_on`,
   `contains`, `connected_to`) and `rel_rule` says which class pairs it may
   link. Impact analysis is a recursive query that stops at cycles.
5. **Identity is separate from attributes.** Identifiers (serial, SMBIOS
   UUID, MAC, FQDN, vCenter MOID, asset tag) live in `ci_identifier`, each with
   a scheme that says whether it is reliably unique. Ordered identification
   rules per class decide how an incoming record matches an existing CI.
6. **Every source keeps its own truth.** Raw records land in `source_record`
   (staging, keyed by the source's own id). Each source's claim for each
   attribute is kept in `ci_attr_claim`, and `recon_rule` says which source
   wins per class and attribute. The winning value is copied to the CI, so the
   decision can be recomputed and explained. A manual edit is a claim from the
   highest-priority source, which works as a lock against discovery.
7. **History is system time, never lost.** Every insert, update and delete
   writes a versioned snapshot and a diff to `ci_history` and
   `ci_rel_history`, grouped by `change_set` (actor, source, request, reason,
   ticket). Pure heartbeats (only `last_seen_at` changed) do not create a
   version. Soft delete with `deleted_at`.
8. **Staleness is explicit.** `last_seen_at` on CIs and relationships, and
   `stale_after` per source, drive retirement candidates.

## Database engine

PostgreSQL is the system of record. See
[ADR 0001](adr/0001-postgresql-core.md) for why, and for where columnar or
graph engines may come in later.

## For the vulnerability scenario

Installed software is not a CI. Packages and their versions live in the
`vuln` module, keyed by their package URL (purl) without version, with CPE as
a second key; each version has a sort key computed in the database, so a
version is compared with the ranges of a feed by a join
([ADR 0037](adr/0037-software-inventory-purl-identity-and-version-keys.md)).
What has software (a host, an image, an application) stays a CI, and so does
the class `software` for a product a person wants as an item.

What an item has comes as **software lists**: what one source says about one
subject (an item, or an image or file hash that items hold). An SBOM is a
run of a source, not claims: a new list of the same source for the same
subject replaces the old one, and two sources keep two lists, whose union is
the inventory of the item
([ADR 0038](adr/0038-software-lists-an-sbom-is-a-run-not-claims.md)).

What a vulnerability affects comes from **feeds** (OSV, CISA KEV, FIRST EPSS,
later NVD and Red Hat), imported from an internal mirror. There is one row
per CVE (an advisory with a CVE alias joins it); each feed keeps its own
statements of affected packages and version ranges, replaced when its
document changes, so feeds that disagree are all kept
([ADR 0039](adr/0039-feed-mirror-layout-and-incremental-import.md)).

Matching is done **per distinct version**, not per install: the answer of
each feed for each version of the estate is kept (affected, to check, or
not affected; a version or range that cannot be compared is never safe). An
**exposure** is a period in which an item has a vulnerability: it opens and
closes with a reason, so its history is never lost, and the reasons are
read from the lists and the matches, not stored twice
([ADR 0042](adr/0042-matching-per-version-exposures-per-item.md)).

## People and organizations

Organizations, teams and people are not CIs. They live in the `party`
module, with their own tables, history and rights
([ADR 0015](adr/0015-people-are-not-cis.md)). People are personal data:
Cairn keeps only a name, an email, the directory account and the sign-in
subject.

A person or a team has a role on a CI (owner, support team, and others):
a contact, `party.ci_contact`, with its history in the party module. The
roles are data (`party.contact_role`). Each CI may have a business
criticality (`ci.criticality`: critical, high, medium or low); its
effective criticality is the highest among the CIs its failure impacts
([ADR 0018](adr/0018-contacts-and-business-criticality.md)).

## Locations

Places are CIs, because a place that fails has impact: an abstract class
`location` with `site`, `building`, `floor`, `room` and `datacenter` under
it. A place is linked to the place it is in, and a host to its place, with
`located_in`; a CI is in one place at most. The location tree and the
location path of a CI are walks up `located_in`
([ADR 0019](adr/0019-locations-are-a-class-subtree.md)).

## Changing the model

An administrator adds and changes classes, attributes, relationship types
and relationship rules through the API (`/metamodel`) or the "Data model"
page, with no code change. The database checks each change against the data
already there, refuses reserved codes, and writes it to
`metamodel.history`; a version number tells the UI to refresh. Attributes
can also be of type URL, email, phone, duration (ISO 8601) and Markdown
text, which the UI shows without raw HTML
([ADR 0020](adr/0020-metamodel-changes-through-the-api.md)).

## Lists, product models and end of support

Lists of values that administrators edit (such as the OS families) live in
`catalog.lookup_list` and `catalog.lookup_value`; an attribute of type
`lookup` takes its values from one list. A value is never deleted: it
becomes inactive and stays valid on the items that have it.

Manufacturers and product models (manufacturer, name, version, kind and the
dates of end of sale, end of support and end of extended support) live in
`catalog.manufacturer` and `catalog.product_model`. An item points to its
model and to its operating system with two columns,
`ci.product_model_id` and `ci.os_model_id`; the rules in
`catalog.class_model_rule` say which kind of model each class may have.
The end of support of an item is the earliest of its two models, with a
status: ended, ending soon (within 180 days), supported or unknown. These
tables belong to no organization: every role reads them
([ADR 0021](adr/0021-lookup-lists-and-product-models.md)).

## Identifiers and uniqueness

An item's serial numbers, host names, MAC addresses and other keys live in
`cmdb.ci_identifier`: a kind, the value as given, its normalized value (per
kind: upper or lower case, host name, MAC address or exact) and the source
that gave it. The kinds are data (`cmdb.identifier_kind`). Each change has a
version in `cmdb.ci_identifier_history`, shown in the history of the item.

An administrator adds uniqueness rules (`cmdb.uniqueness_rule`): on a class
and its subclasses, on an identifier kind or an attribute (or the name), across
all organizations or within each one. Each live item holds its values under
the rules in `cmdb.ci_unique_key`, whose primary key refuses a second holder,
so two writers can never both win. A report lists the pairs of items that
share an identifier or have alike names
([ADR 0024](adr/0024-identifiers-and-uniqueness-rules.md)).

## Attributes on relationships

A relationship type can have typed attributes, such as the protocol and the
port of a data flow (`cmdb.rel_attr_def`). They use the same types and
checks as the attributes of classes, lookup lists included, but not
`ci_ref`. The values live in `cmdb.ci_rel.attrs`; a trigger refuses unknown
codes, wrong types and missing required values. A change of the values is a
change of the relationship: same rights, same organization rules, same
history ([ADR 0025](adr/0025-attributes-on-relationships.md)).

## Class packs

Small packs of classes come with Cairn as metamodel data, one migration each
([ADR 0026](adr/0026-class-packs.md)).

- **Containers and images.** A `container_platform` (an OpenShift or
  Kubernetes cluster) has its nodes as members. A
  `namespace` runs on one platform, and an OpenShift workload in one
  namespace. A workload or an application instance `uses_image` a
  `container_image`, whose digest is an identifier (`image_digest`; a
  global rule is suggested). A bad image impacts who uses it.
- **Database schemas.** A `database_schema` runs on one database instance;
  applications and their instances depend on it (and may have a data flow to
  it), so the impact of an instance reaches them through their schemas.
- **Network (inventory only).** Switches, routers, firewalls and load
  balancers are `network_device` items, located in a place and cabled to
  hosts. A `subnet` has a network (`cidr`); an `ip_address` is `in_subnet`
  one subnet and `assigned_to` one host or device. The database keeps each
  address inside the network of its subnet and stores addresses and networks
  in one form (`fd00::1`, `10.1.2.0/24`); rules per organization on the
  network and the address are suggested.
- **Storage.** Arrays, NAS and tape libraries are `storage_device` items. An
  array `contains` its `logical_volume` items (with a WWN identifier), a NAS
  its `file_share` items, and a host `mounts` them, with the mount point and
  the access on the relationship.
- **Racks and power.** A `rack` and an `enclosure` are places. An item in a
  rack has its position (`position_u`, `height_units`) on its `located_in`
  link; the database keeps the units inside the rack and free (a key table,
  `cmdb.rack_unit`, holds each unit taken, over every organization). PDUs
  and power sources power devices with `powered_by`; several power providers
  are alternatives.
- **End-user devices.** PCs, mobile phones, tablets and peripherals are
  `end_user_device` items; a global rule on the IMEI is suggested. The
  person who uses one is a contact with the role `device_user`; software
  runs on a PC.
- **CI groups.** A `ci_group` (an application landscape, a patch group, a
  project) has members: any CI may be `in_group` any number of groups, and a
  group may be in a group. Membership carries no impact.
- **Software licences.** A `software_licence` item is a licence contract
  (publisher, kind, metric, quantity, start and end, contract reference,
  never a key); it `licensed_for` ("covers") the items it covers, with no
  impact ([ADR 0048](adr/0048-licences-a-class-pack-and-the-licences-of-sbom-components.md)).
  The licences that SBOMs give for their components are not items: they are
  kept on the components of each software list.
- **Components of applications.** A `component` is a part of an
  application that one repository builds and that is deployed (a back end,
  a front end, a batch), with a kind, a language and a build tool. An
  application `contains` its components; an application instance or an
  OpenShift workload is `instance_of` a component. A bad component impacts
  its instances, and through them its application, so an SBOM on a component reaches the
  instances of every unit. A component holds the keys of the delivery tools
  as identifiers (`git_url`, compared without scheme, user, port and
  `.git`; `maven_coordinates`, `npm_package`, `image_repository`,
  `sonar_project_key`), an instance or a workload the run-time keys
  (`k8s_workload`, `image_digest`, `file_sha256`)
  ([ADR 0049](adr/0049-components-and-instance-of.md)).
- **Records linked to items.** A Git repository, a Sonar project or a
  package is not an item: it stays a record of its source, linked to an
  item by a person (`recon.record_link`: record, item, role, how and by
  whom). A record may link to several items (a repository that builds
  several components). A link a person marked wrong is kept as a refusal.
  A link is visible with its item; the record itself only to those who
  read the records of its source
  ([ADR 0050](adr/0050-record-links-by-hand.md)).
- **APIs.** An `api` item is one in-house API, per contract and major
  version, with a style, a major version, the address of its
  specification, a base path and a visibility; its major versions share an
  `api_id` identifier. A component `provides` an API (a bad component takes
  the API down) or `consumes` it (a down API hits the consumer), with the
  criticality, protocol, authentication and version of the consumer on the
  link. The criticality softens impact: `degraded` never makes the consumer
  down, `optional` carries no impact at all
  ([ADR 0051](adr/0051-apis-provides-consumes-and-optional-consumers.md)).

## Tenancy

Every CI belongs to one organization of the party tree, its owner
(`ci.org_id`, [ADR 0017](adr/0017-tenancy-every-ci-belongs-to-one-organization.md)).
A tenant is an organization with its sub-organizations; the IT department
that runs the shared infrastructure is an organization too, and its
organizations can be marked `shared_read`. A CI written without an owner
gets the default organization. The owner is checked by triggers through
functions the two modules publish, not by a foreign key across modules.

Who may change the CIs of an organization is data too: a grant
(`rights.org_grant`) gives a person, a team or a machine client `read`,
`write` or `overseer` on an organization and its subtree, with its history.
Once an administrator turns the check on, triggers refuse a write outside
the caller's write scope (step 2 of ADR 0017). Once reading by organization
is on too, PostgreSQL row level security shows a signed-in caller only the
CIs of their organizations and of the shared ones, the relationships whose
two ends they see, and the versions written while the CI belonged to one of
them (step 3). Impact walks the full graph and counts the hidden CIs.

## Lifecycle rules, retired and deleted items

An administrator may say which changes of lifecycle the items of a class may
make (`metamodel.lifecycle_transition`); the rules of a class hold for the classes
under it unless they have their own, and with no rules every change is allowed.
The database refuses any other change. Retired and Disposed are obsolete states
(`lifecycle_state.is_obsolete`): lists, search and reports leave such items
out unless asked for, but they stay live and keep their values. A deleted item
can be restored by someone who may delete items of its class: its values must
still be free under the uniqueness rules, and its relationships come back when
the relationship rules still allow them
([ADR 0027](adr/0027-lifecycle-transitions-retired-and-deleted-items.md)).

A copy of an item (`cmdb.copy_ci`, migration 0070) is a new item with the
class, attributes, criticality and product models of the item, a new name
and the lifecycle Planned. It never takes what must be unique or what
belongs to the item's own past: identifiers, attributes a uniqueness rule
covers (the caller may give new values), claims, software lists, exposures,
linked records and history. On request it takes the contacts
(`party.copy_ci_contacts`, which needs the right to change the copy) and
the relationships of chosen types in which the item is the source (both
directions for a symmetric type, each in its own direction), without a
place in a rack.

## Sources and runs

Reconciliation (phase 4) lives in the module `recon`, schema `recon`
([ADR 0028](adr/0028-reconciliation-sources-runs-and-the-identity-of-a-run.md)).
A source (`recon.source`) is an origin of data: vCenter DC1, the directory, a
finance file. It has a code that never changes, a kind (`file`, `push`,
`connector`, and one seeded `manual` source for edits by hand), a default
owner organization, the Keycloak subject of its machine client and the roles
its runs write with. Its connection settings (`recon.source_config`) name a
secret and never hold one. Only administrators change sources; every change
is in `recon.config_history` with its change set.

A run (`recon.run`) is one delivery of records. The source's client opens it,
sends batches of records and completes it with the counts it sent; a run
whose counts differ from what arrived fails, so a half-sent list never counts
as a full one. The batches of an open run wait in `recon.run_record`; a
batch sent twice changes nothing. When the counts match, they move to
`recon.source_record`, the latest state of each record of each source
(source, type, key) from runs that completed, not one copy per run: a new
payload moves `last_changed_run`. A loaded run blocks the next run of its
source until it is matched (step 2) or cancelled. Runs and records are read
only by those who may write the source's organization.

## Mapping, identification and the plan

A run that is complete gets the job `recon.run`
([ADR 0029](adr/0029-reconciliation-mapping-identification-and-the-plan.md)).
It reads the records as the source (its subject and roles), so it sees only
the items the source may read, and it writes nothing to items yet:

- **Mapping** (`recon.source_mapping`): per record type, one row per field of
  the item (class, name, lifecycle, organization, an attribute or an
  identifier), from one field of the record with a small transform (trim,
  lower, upper, a value table, a fixed value). A type without rows uses
  Cairn's own field names and creates no items. Only the `name` row, or an
  `identity` row (Cairn's own field names), lets a source create items.
- **Owner** (`recon.org_rule`): the first owner rule of the source that fits
  a field of the record, else the organization the record names, else the
  source's own. An item that exists keeps its owner unless the rule says
  `move`.
- **Identification** (`recon.ident_rule`): ordered rules per class; the
  nearest class with rules holds. A person's decision comes first, then the
  item of the run before (sticky), then the first rule for which the record
  has every identifier and an item matches. Two items are `ambiguous`; an
  item of another class branch is a `conflict`. Both wait in the review
  queue, where a person links the record, makes it a new item or ignores it.
- **Plan** (`recon.run_item`): one row per record the run acts on, with its
  action (create, update, unchanged, review, error, skip) and the changes.
  The run ends `planned` with its counts; applying is step 4.

## Claims and which source wins

What each source says about each field of each item is a claim
(`recon.ci_attr_claim`, [ADR 0030](adr/0030-reconciliation-claims-winner-rules-and-the-manual-lock.md)):
the fields `name`, `lifecycle`, `organization`, `criticality`,
`product_model`, `os_model` and `attr:<code>`. The winner is computed, not
stored (`recon.claim_ranked`): the lowest priority, then the newest claim,
then the source code. The priority of a source is its own (edits by hand 0,
files 50, others 100), unless a rule (`recon.recon_rule`) gives it another
one for a field, or for every field, of a class and its subclasses.

An edit by a person (origin `ui`, `api` or `csv`) is a claim of the source
`manual` for each field it changed. It wins by default: this is the lock
against a sync. A field that a source manages (a rule puts it before edits
by hand, and it claims the field of that item) cannot be changed by hand.
Unlock removes the claim of `manual` and writes the next winner to the item
(refused when that winner is a claim the caller may not read). The apply step
of a run (step 4) must lock the item row (`for update`, by id) before it
writes claims, so that it and an edit by hand see each other's claims.
The claims are read with their item; `GET /cis/{ci_id}/sources` explains
them, and the "Sources" section of the item page shows it. That answer also
lists the records of the sources linked to the item; their raw payload is
given only to a caller who may see the records of the source: a role that
may write, inside the organization of the source (migration 0036). A role
that only reads sees the records without payload.

## Applying a run

After the plan, the job applies the run in batches
([ADR 0031](adr/0031-reconciliation-the-apply-step.md)). The first run of a
source, and each run of a source in review mode, waits in `planned` until a
person approves it (`POST /sync-runs/approve`); only an administrator
approves a first run. `POST /sync-runs/cancel` stops a run; the batches
already applied stay. Only one run applies at a time.

Each batch is one change set with the origin `sync`, the actor
`source:<code>` and the run (`recon.run_change_set`). It locks the items it
writes by id (`for update`), creates the new items, keeps the claims of the
source, writes the values that win, adds the identifiers of the records and
the relationships they give (`recon.rel_claim.record_id`). A relationship is
deleted only when the source made it and no other source claims it. A field
set by hand that wins keeps its value, and the record says which claim wins.
A batch first runs as one statement per step; when a record fails (no right,
no write scope, a refused lifecycle change, wrong data), it runs again one
record at a time and the failing records become errors. The run keeps its
last applied batch and a heartbeat (`applied_batch`, `heartbeat_at`): a job
that stops goes on from the next batch, and a batch applied twice writes
nothing. A run of the same data writes no version and no change set. Items
seen again get a new `last_seen_at` at most once a day
(`recon.run_seen`).

The "Sync runs" page (migration 0041) lists the runs a person may read, with
their records, the records with an error, and the change sets of the run
with the items each one changed (`GET /sync-runs/change-sets`). The review
queue gives the raw payload of a record under the same rule as the explain
panel. A file sent to the import by hand and not imported within 24 hours is
cancelled by the daily job `recon.expire_uploads`: its records are closed and
no longer count as a source that sees an item.

## Missing records and the safety stop

([ADR 0032](adr/0032-reconciliation-missing-stale-and-safety-stop.md)).
Only a full run says that a record is missing. After `missing_grace_runs`
full runs without it, the source loses its claims on the item, and each field
takes the next winner. When a sync made the item and no other source still
sees it, the policy of the source applies: `nothing`, `mark` (default, the
record is `gone`), `retire` (through the lifecycle rules) or `delete` (soft
delete). An item a person made, or that another source sees, only loses the
claims. A record sent again gets its claims back; its item is restored when a
sync deleted it, and waits in the review queue (`suppressed`) when a person
deleted it. For a source that never sends a full list, a record not seen for
`stale_after_hours` counts as missing inside a run of that source. A source
that stops sending retires nothing: a daily job only notes "no successful
run since" (`recon.source_silence`).

Before it writes, a run waits in `planned` with a `stop_reason` when it is
the first run, its mode is `review`, it has no record, or it passes a limit
of its source: missing records, creates or updates (in % of the records), or
a full run with fewer records than the last one.

## Files on the engine

([ADR 0033](adr/0033-reconciliation-mapped-csv-import-on-the-engine.md)).
A CSV file is a run of a source of the kind `file`. Its rows are the records
of the run (type `row`, the cells by column name), and the run keeps the
header and a mapping of its own (`recon.run_mapping`), proposed from the
column names. The person changes the mapping, the run is planned, and the
person approves it: all or nothing (`run.atomic`, every batch in one
transaction, at most 20,000 records) or in batches. The seeded source
`manual-import` is the import by hand: each file is its own run
(`run.own_records`, keys `<run>:<line>`), written as the person who sent it,
with `manual` claims and change sets of origin `csv`. Its records are
closed when the run ends. The old CSV import (`cmdb.import_cis`) is not
changed.

## The JSON bundle

([ADR 0034](adr/0034-reconciliation-json-bundle-loader.md)). A bundle is
one JSON file of items in Cairn's own field names, with their links by key.
It loads as one run of a push source (records of the type `ci`, the
identity mapping), through `POST /imports/bundle` or
`python -m cairn.recon.load bundle.json`. A link to a key that is not in
the bundle stops the load. Loading the same bundle again writes nothing.

## Connectors, people and teams

([ADR 0035](adr/0035-reconciliation-connector-toolkit-and-party-sync.md),
[docs/connectors.md](connectors.md)). A connector yields records with the
toolkit `cairn.recon.sdk`; the records go through the push API or, for a
connector that runs in the worker (job `recon.collect`), the same SQL
functions. Records of the types `person`, `team` and `membership` are not
items: the party module writes them (`party.sync_parties`), matched by
external id, then username, never by name. A missing person or team is
deactivated, never deleted. Claims are not used for them.

## Saved searches

([ADR 0055](adr/0055-reporting-module-saved-searches-are-definitions.md)).
The module `reporting` (schema `reporting`) keeps saved searches
(`saved_query`), the stars of people (`favourite`) and the versions of
shared searches (`history`). A saved search is a definition, not data: it
holds the query of the filter engine
([ADR 0052](adr/0052-one-filter-engine-compiled-in-the-database.md)), and
running it runs the engine as the caller, so each person gets the items
they may read. Its owner is the Keycloak subject of the change set that
saved it; who sees it is `private`, `organization` (the readers of one
organization) or `everyone`. The code of a search is made from its name and
never changes. A search that names a field the model no longer has stays
stored and is marked "needs a fix". Row level security filters all three
tables.

## Data quality rules

([ADR 0058](adr/0058-data-quality-rules-run-on-the-whole-cmdb.md)).
The module `reporting` keeps the data quality rules (`quality_rule`): a
scope (a query of the filter engine: the items the rule checks) and a test
(a filter), with `test_finds` (`errors`: the items that match the test are
wrong; `valid`: the items that do not match it are wrong), a category, a
severity and a state (`ok` or `broken` with a message). Rules are global:
every role reads them, only administrators write them, and each write is a
version in `history`. The job `reporting.quality_run` runs them every
night in the worker, on the whole CMDB. An item that breaks a rule has one
row in `quality_finding` (with the organization of the item and `since`,
when a run first found it wrong) until a run finds it right again.
`quality_daily` keeps, per day, rule and organization, the items checked
and the items in error, for ever. `quality_run` keeps each run with the
number of rules run and broken, and no count of items. Findings and daily
counts belong to the organization of their item: row level security
filters them as the items.

## Dashboards

([ADR 0059](adr/0059-dashboards-are-widgets-computed-as-the-caller.md)).
The module `reporting` keeps dashboards (`dashboard`): a name, an owner,
who sees it (as a saved search) and a list of at most 12 widgets. A widget
is a definition: a count, the counts per value of a field (`group_by`: the
class, the organization, a list value, yes or no, a model, or a date by
month), the first rows of a query, or the data quality errors per rule. It
holds a query of the filter engine or the code of a saved search. No number
is stored: the numbers are computed each time as the reader, so each reader
gets the counts of the items they may read. A widget that names a field the
model no longer has is marked "needs a fix". Row level security filters
the table as the saved searches.
A person stars dashboards as saved searches: `favourite` holds both kinds
of star (`query` or `dashboard`), each the person's own.

## Past state

([ADR 0057](adr/0057-past-state-is-read-from-history.md)).
The state of an item at a past time is read from history, with no new
data: its version in `ci_history` whose period (`valid_from` to
`valid_to`) holds that time, its relationship versions in `ci_rel_history`
that hold it, and the last version of each of its identifiers in
`ci_identifier_history` written by then. GiST indexes on the period
(`ci_history_period`, `ci_rel_history_period`) and the two ends of a
relationship version as columns (`source_ci_id`, `target_ci_id`) serve
these reads. The policies of the history tables decide what a reader sees:
the periods when the item belonged to one of their organizations.
Contacts, software, exposures, claims, impact, the location path and
`last_seen_at` are not kept by date. Names of classes, organizations and
product models are those of today.

A search or an export may be asked as of a past time (the key `at` of a
query, migration 0065): the engine reads the versions valid then, with
their relationships and identifiers of that time. Contact tests and
`last_seen_at` are refused at a date.

## Bulk delete

([ADR 0060](adr/0060-bulk-delete-after-a-preview-all-or-nothing.md)).
Many items can be deleted in one change set, with a reason, all or none,
after a preview. A delete in bulk is the same soft delete as one by one:
the items keep their history and can be restored. What else goes away
with an item is counted by the module that holds it, through a function it
publishes under one name, `<schema>.ci_delete_effects(uuid[])`:
identifiers (`cmdb`), notes, web links, files and ticket links
(`collab`), contacts
(`party`), software lists and open vulnerabilities (`vuln`), linked
records (`recon`). No table is added.

Many items can also be changed in one change set, with a reason, all or
none, after a preview (migration 0069): lifecycle, owner organization,
criticality, product models and attributes. A change in bulk is an edit
by hand like any other: each item gets a version, and each changed field a
claim of `manual`, which locks it against the sources (ADR 0030). A field
a source manages is refused.

## Notes and web links

([ADR 0067](adr/0067-notes-links-and-files-live-in-a-module-of-their-own.md)).
The module `collab` (schema `collab`) keeps the notes and the web links
of an item. A row belongs to its item and holds no copy of its
organization: whoever reads the item reads them (row level security
through `cmdb.ci_info`). A note is Markdown and never changes; its author
or an administrator removes it, and then its text is erased while who
and when stay. Read-only roles may add notes to the items of their
grants. Links (an http or https address and a label) need the right to
change the item; their versions are in `collab.history`.

Files ([ADR 0068](adr/0068-attachments-are-stored-in-postgresql.md),
migration 0080) are in the same module and follow the same rights as
links: `collab.attachment` (name, size, SHA-256, a type found from the
first bytes, the scan state) and `collab.attachment_blob` (the bytes,
apart, so a list never reads them). At most 10 MiB per file and 50 files
per item, checked by the database too. A removed file keeps who and when;
the daily job `collab.purge` deletes its bytes 30 days later.

Ticket links ([ADR 0069](adr/0069-ticket-links-with-a-url-template-built-in-the-database.md),
migration 0081) are in the same module too. `collab.ticket_system` holds
the ticket tools (Jira, GLPI): a URL template with `{ref}`, an optional
pattern of references, the default one; administrators manage them and
none is seeded. `collab.ci_ticket` links an item to one reference of a
tool, with the rights of web links. The address is never stored:
`collab.ticket_url` builds it, with the reference percent-encoded. The
ticket of a change (`change_set.ticket_ref`) links to the default tool in
the history of an item, when `collab.change_ticket_urls_json` (the
database runs the pattern) gives its address.

## Events

Events ([ADR 0070](adr/0070-events-are-read-from-history-by-the-worker.md),
migration 0082) live in the module `notify` (schema `notify`). An event is
one fact that happened (`ci.created`, `ci.updated`, `ci.lifecycle_changed`,
`ci.moved`, `ci.moved_out`, `ci.deleted`, `ci.restored`, `rel.created`,
`rel.deleted`, `note.added`, `attachment.added`, `link.added`,
`ticket.linked`), with the organization it belongs to, the item, the codes
of the changed fields, the origin, the actor and the change set. Events
are not history: they are read from history by the job worker, through the
flag `cmdb.change_set.events_pending` and the functions each module
publishes under one name, `<schema>.events_of(bigint[])`. They are kept 30
days (`notify.setting`). Nothing on the write path changes.

## Webhooks and triggers

Webhooks ([ADR 0071](adr/0071-webhooks-signed-allow-list-of-hosts-at-least-once.md),
migration 0083) live in the module `notify` too. A **webhook**
(`notify.webhook`) is an https address outside Cairn and the *name* of the
secret that signs its calls (never the secret). A **trigger**
(`notify.trigger`) says which event types of which organization (with its
subtree; none: every organization) go to which webhook. A **delivery**
(`notify.delivery`, the outbox) is one call to make, with up to 100 events
of one trigger and one organization, its attempts, the status of the last
answer and a short error code; deliveries are made in the transaction that
inserts the events and sent only by the job worker. `notify.history` keeps
the versions of webhooks and triggers. Every table is for administrators
only. A call holds no attribute value: ids, names, the codes of the changed
fields, who, why and the ticket of the change.

Since migration 0084 ([ADR 0072](adr/0072-triggers-filter-the-events-with-the-filter-engine.md))
a trigger also has origins (default: every origin but `sync`), a class
(with its subclasses) and a condition, stored as a `where` of the filter
engine and run by it. A trigger whose class or condition no longer fits
the model is `needs_fix` and skipped. The enabled triggers are also the
volume guard: an event is made only when one of them listens to its type
from its origin.

Since migration 0085 ([ADR 0073](adr/0073-notifications-in-cairn-one-line-per-person-and-change.md))
a trigger has an action: `webhook` or `notify`. A `notify` trigger has
recipients (people, teams, contact roles of the item) and writes
`notify.notification`: one line per person, trigger, change set and
organization, with a count of items and names and codes only. A person gets
a line only when they may read the organization; they read only their own
lines (policy `notification_own`), and mark them read (`read_at`). Read
lines go after `notification_days` (90).

Since migration 0086 ([ADR 0074](adr/0074-email-plain-text-one-mail-per-person-and-pass.md))
the lines may also go out by email: `notify.delivery` has the channel
`email`, with the person (never the address, read only when the mail is
sent), the lines of the mail (at most 20) and the count of the others. A
pass queues one mail per person. `notify.person_setting` holds the email
settings of a person (mentions, "my items", the other notifications, the
language of the mails); each person reads and writes only their own row.

Since migration 0087 ([ADR 0075](adr/0075-mentions-are-resolved-as-the-author-and-need-no-trigger.md))
a note may mention people (`@username`): `collab.note_mention` holds, for
a note, the people whose user name it names, resolved once, as the author,
among the people the author may see. The event `note.added` carries their
ids, and the pass writes one line of kind `mention` per note and person
who may read the item, with no trigger.

Since migration 0088 ([ADR 0076](adr/0076-date-alerts-fire-once-per-date-and-threshold-and-are-set-based.md))
`notify.date_alert` holds an alert before a date (a scope, a date field, the
thresholds in days, who is told) and `notify.date_alert_sent` what was
already told, unique on item, date and threshold. A nightly job fires the
smallest threshold reached, once, as events of type `date.approaching`, and
the pass writes one line of kind `date_alert` per person, alert, night and
organization, only for organizations the person may read.

## Templates

([ADR 0063](adr/0063-templates-of-items-outside-the-data-model.md)).
A template keeps the values a new item of a class starts with: lifecycle,
business criticality, product model, operating system and attributes. It
is not an item and not part of the data model, so it lives in the schema
`catalog` (`catalog.ci_template`, versions in
`catalog.ci_template_history`), not in `cmdb`. It belongs to one
organization, or to none (for every organization). Its values are checked
against the data model when they are saved; a required attribute may be
missing. The form of a new item fills its fields from a template, and the
item is made by the normal create.
