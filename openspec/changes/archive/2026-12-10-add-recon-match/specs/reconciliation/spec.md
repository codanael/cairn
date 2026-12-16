# Delta for reconciliation

## ADDED Requirements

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
