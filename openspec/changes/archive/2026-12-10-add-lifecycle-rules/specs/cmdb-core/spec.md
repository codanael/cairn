# Delta for cmdb-core

## ADDED Requirements

### Requirement: Allowed lifecycle transitions

An administrator SHALL be able to set, per class, the allowed changes of lifecycle (`from`, `to`). The rules of a class
SHALL hold for its subclasses unless a subclass has rules of its own (the nearest class with rules wins); rules on the
class `ci` SHALL be the default for every class. A class whose branch has no rules SHALL allow every change. The
database SHALL refuse any other change with a plain message (422) for every writer; a new item MAY start in any state
and keeping the state SHALL always be allowed. An unknown state or a transition from a state to itself SHALL be refused
(422), an unknown class SHALL answer 404.

#### Scenario: AC1 rules and inheritance

- **WHEN** an administrator sets rules on `ci` and on `host`, then a client moves a server and an application
- **THEN** the server follows the rules of `host`, the application those of `ci`, a refused change answers 422 with
  the states allowed, a disposed item cannot leave its state, and once the rules of `host` are removed the server
  follows `ci`; a change made in SQL is refused too

### Requirement: Rules are part of the data model

Only an administrator SHALL change the rules (403 otherwise). Every transition added or removed SHALL be a change of
`GET /metamodel/history` (kind `lifecycle_transition`) with its change set, and SHALL raise the metamodel version.
Every role SHALL read the rules.

#### Scenario: AC2 administrators and history

- **WHEN** a product owner and then an administrator set the rules of `host`, and the administrator removes one
- **THEN** the product owner gets 403, the history has the added and removed transitions by the administrator, and the
  version grows

### Requirement: CSV import and the rules

The dry run and the apply of a CSV import SHALL report a refused change of lifecycle of an existing item as an error of
the row.

#### Scenario: AC3 CSV

- **WHEN** a file moves one item along an allowed change, another along a refused one, and creates a retired item
- **THEN** the first is an update, the second an error that names the states, the third a creation

### Requirement: Obsolete items hidden by default

Retired and Disposed SHALL be obsolete states (`is_obsolete` on `GET /lifecycle-states`). `GET /cis` and
`GET /reports/duplicates` SHALL leave obsolete items out unless `include_obsolete=true`. An obsolete item SHALL still
open by its id.

#### Scenario: AC4 hidden

- **WHEN** an active and a retired server share a serial number and a disposed one exists
- **THEN** the list and the report show only the active one, with `include_obsolete=true` they show all, and the
  retired one opens by its id

### Requirement: Deleted items and restore

`GET /deleted-cis` SHALL list the deleted items the caller may read, latest first, with who deleted them and why, with
the filters `q` and `class`. `POST /cis/{ci_id}/restore` SHALL bring a deleted item back with the relationships deleted
with it whose other end is live. A value another item holds now under a uniqueness rule SHALL be refused (409) and
nothing restored. A relationship a rule or the rights refuse now, or whose other end is deleted, SHALL stay deleted and
be listed with the reason; the other end SHALL be locked before its state is read. An item that is not deleted SHALL
answer 409; an unknown one 404. The history SHALL show the restore of the item and of its relationships in one change
set.

`POST /relationships/{rel_id}/restore` SHALL bring one deleted relationship back, through the same checks as adding
it (the `link` right, the write scope, the relationship rules), so that a relationship a restore left deleted can come
back later. Both ends SHALL be live (422 otherwise). A relationship that is not deleted SHALL answer 409, the same live
relationship 409, an unknown one 404.

#### Scenario: AC5 restore

- **WHEN** a client deletes an application linked to a database, lists the deleted items and restores it; then
  restores a server whose name a new server took; then restores a host whose VM now runs on another host
- **THEN** the list names the application with who and why, the application and its link come back, the server is
  refused with 409, and the host comes back without the link of the VM, which is listed with "at most 1"

#### Scenario: AC5b restore one relationship later

- **WHEN** a client deletes an application, then the database it depends on, restores the application, then the
  database, then the link alone; and restores a host whose VM now runs on another host, then that link alone, before
  and after removing the other link
- **THEN** the application's restore lists the link with "the other end is deleted", restoring the link answers 422
  until the database is back, then 200 and the link is live; the VM's link answers 422 "at most 1", then 200; a second
  restore answers 409

### Requirement: Rights and tenancy of restore

Restoring SHALL need the `delete` right on the class and write access to the organization of the item. A caller SHALL
only list and restore items they may read; a relationship to an item they may not read SHALL stay deleted and not be
named, and restoring it alone SHALL answer 404 as an unknown id. Someone who reads both ends SHALL be able to restore
it alone. The lifecycle rules SHALL hold for a scoped caller too.

#### Scenario: AC6 scoped caller

- **WHEN** a unit user deletes an item linked to an item of another unit, lists the deleted items, and restores it
  with a role without the delete right, then with their own role; then tries to restore an item of the other unit
- **THEN** the list shows only their item, the first restore answers 403, the second restores the item without the
  hidden link and names nothing of the other unit, and the other unit's item answers 404

#### Scenario: AC6b a relationship a scoped restore skips

- **WHEN** a unit user deletes and restores an item linked to an item of another unit, then tries to restore that link
  alone; then an administrator restores it alone
- **THEN** the restore result names nothing, the unit user gets the same 404 as for an unknown id, and the
  administrator finds the link in the history of the item and restores it
