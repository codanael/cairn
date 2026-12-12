# Delta for cmdb-core

## ADDED Requirements

### Requirement: A preview of a delete

`GET /cis/{ci_id}/delete-preview` and `POST /bulk/cis/delete` without
`apply` SHALL say what deleting the items does, and SHALL write nothing:
the number of items and a token of the set, the ids asked that are not
live items the caller may read, the items by class, the items the caller
may not delete with the reason, the relationships deleted with the items
by type and direction, the items that depend on them (those the caller may
read, with their highest criticality, and a count of the others), and a
count per kind of what else goes away, from a function each module
publishes (identifiers, contacts, software lists, open vulnerabilities,
linked records). The items SHALL be a list of ids (at most 2,000) or the
live results of a query of the filter engine (at most 2,000, without a
date). Everything SHALL run as the caller.

#### Scenario: AC1 the preview writes nothing

- **WHEN** one item and a set of two linked items are previewed
- **THEN** no change set, version or delete is written, the relationships,
  the impact and the counts of contacts and identifiers are those of the
  items, and the relationship between the two items counts once

#### Scenario: AC2 nothing of other organizations

- **WHEN** a scoped caller previews a shared server that hosts items of
  another unit, and sets with ids of that unit
- **THEN** the answers name nothing of the other unit, its items depend on
  the server only as a count, and its ids are only "missing"

### Requirement: A bulk delete, all or nothing

`POST /bulk/cis/delete?apply=true` SHALL delete every item of the set in
one statement and one change set with the reason, or none. A reason and
`expected_count` SHALL be required (422). When the live items of the set
are not `expected_count`, or their token is not `expected_token` when
given, nothing SHALL be deleted and the answer SHALL be 409. The triggers
SHALL check the `delete` right and the write scope of every item, also by
SQL as `cairn_scoped`; one refusal SHALL cancel the whole call (403). The
call SHALL be kept in the log of API calls with its change set.

#### Scenario: AC3 apply writes all, in one change set with the reason

- **WHEN** two items are deleted in bulk with a reason
- **THEN** both are deleted, with their relationships, in one change set
  with that reason, the log of API calls holds the call with that change
  set, and an item can be restored after

#### Scenario: AC4 a row the caller may not change cancels the whole call

- **WHEN** a product owner deletes an application of their unit and a
  shared server
- **THEN** the preview names the server with the reason, the apply answers
  403 and deletes nothing, and the same by SQL as `cairn_scoped` is refused
  with CMD03

#### Scenario: AC5 a set changed between preview and apply

- **WHEN** an item of the set is deleted and another one starts to match
  the query after the preview
- **THEN** the apply by ids, by query with the token, and by query with
  the old count each answer 409 and delete nothing

#### Scenario: AC6 2,000 items on the large seed

- **WHEN** 2,000 items of the large seed are previewed and deleted
- **THEN** each step stays well under the limit of the test (about 0.5 s
  and 5.5 s measured on PostgreSQL 16)
