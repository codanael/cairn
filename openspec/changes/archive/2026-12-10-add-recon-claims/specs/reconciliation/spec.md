# Delta for reconciliation

## ADDED Requirements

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

#### Scenario: AC5 another unit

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
