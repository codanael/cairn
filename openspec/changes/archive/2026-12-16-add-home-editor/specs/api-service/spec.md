# Delta for api-service

## ADDED Requirements

### Requirement: What needs the caller on their items

`GET /home/attention` and `GET /home/changes` SHALL each run one SQL
statement as the caller, so that row level security and tenancy apply.
The caller's items SHALL be the items where the caller's person or one
of their teams is the owner, the business owner, the technical owner or
the support team, among the items the caller may read. An item of
another unit SHALL never show, even when a team of the caller is its
contact. A caller with no person, and sign-in off, SHALL get an empty
answer with `person: false`, not an error.

#### Scenario: AC1 the owner sees the counts and the items that need them

- **WHEN** a person who owns items calls `GET /home/attention`
- **THEN** the answer gives the number of their items, of those with an
  open vulnerability, past end of support and with a data error, and the
  items with at least one reason (exploited or critical CVE with no
  decision in force, ended support, no owner, no support team or no
  criticality for an application or business service, data error), the
  most critical first, each reason with a detail and since when

#### Scenario: AC2 another unit's items never show

- **WHEN** a person of unit B is in a team that is a contact of items of
  unit A, and reads only unit B
- **THEN** neither read names, counts or leaks an item of unit A, and a
  person of unit A never sees an item, a CVE or a rule finding of unit B

#### Scenario: AC3 recent changes

- **WHEN** a person calls `GET /home/changes`
- **THEN** the newest versions of their items come first, with the
  actor, the origin, the reason and the labels of the fields changed,
  and a version written while the item was in an organization the
  caller cannot read is not given

#### Scenario: AC4 no person

- **WHEN** a signed-in user who is no person of Cairn, or anyone with
  sign-in off, calls either read
- **THEN** the answer is 200 with `person: false` and nothing in it
