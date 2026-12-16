# Delta for cmdb-core

## ADDED Requirements

### Requirement: A preview of a bulk change

`POST /bulk/cis/update` without `apply` SHALL say what changing the items
does, and SHALL write nothing: the number of items and the token of the
set, the ids that are not live items the caller may read, the items whose
values change and those that have them already, the number of items per
field that changes, the old and new values of the first 50 items, the
items the caller may not change so with every reason (no right, outside
the write scope, a lifecycle change the rules do not allow, an attribute
or value the class does not take, a field managed by a source), and the
number of items that get the lock against the sources. The items SHALL be
named as for the bulk delete. The fields SHALL be the lifecycle, the
organization, the criticality, the product models and the attributes. A
value no item can take SHALL be refused for the whole call (422).
Everything SHALL run as the caller.

#### Scenario: AC1 the preview writes nothing

- **WHEN** three items are previewed with a new lifecycle and criticality
- **THEN** no change set, version or claim is written, and the answer
  gives each item with its old and new values, the count per field, and
  the lock warning for three items

#### Scenario: AC2 nothing of other organizations

- **WHEN** a scoped caller previews a change of ids of another unit, and
  of a query
- **THEN** the answers name nothing of the other unit, its ids are only
  "missing", and an organization the caller may not read is refused

### Requirement: A bulk change, all or nothing

`POST /bulk/cis/update?apply=true` SHALL change every item of the set
whose values change, in one statement and one change set with the reason,
or none. A reason and `expected_count` SHALL be required (422). When the
set changed since the preview, nothing SHALL be changed and the answer
SHALL be 409. The triggers SHALL check every rule of an edit of one item;
one refusal SHALL cancel the whole call. Each changed field SHALL get a
claim of `manual`. The call SHALL be kept in the log of API calls.

#### Scenario: AC3 apply writes all, in one change set with the reason

- **WHEN** two items are changed in bulk with a reason
- **THEN** both get one version in one change set with that reason, each
  changed field a manual claim, and the log of API calls holds the call

#### Scenario: AC4 a row the caller may not change cancels the whole call

- **WHEN** a product owner changes an application of their unit and a
  shared server
- **THEN** the preview names the server, the apply answers 403 and
  changes nothing, and the same by SQL as `cairn_scoped` is refused with
  CMD03

#### Scenario: AC5 rules of the items

- **WHEN** a lifecycle change the rules refuse, or a value of the wrong
  type, is asked for one item of the set
- **THEN** the preview names the item with the reason, and the apply
  answers 422 and changes nothing

#### Scenario: AC6 a field managed by a source

- **WHEN** a source ranks before edits by hand for a field of an item of
  the set
- **THEN** the preview names the item ("managed by the source"), the apply
  answers 422 and changes nothing; without that rule, the preview counts
  the item among those where a source gives the field

#### Scenario: AC7 a set changed between preview and apply

- **WHEN** an item of the set is deleted and another one starts to match
  the query after the preview
- **THEN** the apply by ids, by query with the token, and by query with
  the old count each answer 409 and change nothing
