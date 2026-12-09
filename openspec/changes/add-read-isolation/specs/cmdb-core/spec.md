# Delta for cmdb-core

## ADDED Requirements

### Requirement: Read isolation by organization

When read isolation is on, a signed-in caller without the `admin` role SHALL see only the CIs of the organizations
their grants cover (any level, each with its subtree) and of the organizations marked `shared_read`; a relationship
only when both of its ends are visible; a CI version only when the caller may see the organization that owned the CI
when the version was written (versions written before migration 0014: the current owner); a relationship version
only when the caller may see the owners of both ends when the version was written (versions written before migration
0016: the owners at the migration). The database SHALL enforce
it with row level security, for every endpoint. An item the caller may not see SHALL answer as an id that does not
exist (404, or 422 "unknown" for a reference). Administrators, sign-in off and trusted callers (worker, migrations,
demo loader) SHALL see everything. The switch SHALL be off after the migration, SHALL need the check of writes, and
only an administrator SHALL change it.

#### Scenario: AC1 the leak suite

- **WHEN** a product owner of unit A calls every GET operation of the OpenAPI document, with the ids of unit B where
  an operation takes an id, and with queries that name unit B
- **THEN** no name or id of unit B, of its people, teams, grants or relationships, or of the parent organization,
  appears in any answer, and the items of unit B answer 404

#### Scenario: AC2 writes to hidden items

- **WHEN** the same caller changes or deletes a CI or a relationship of unit B, links a CI to a CI of unit B, or moves
  or creates a CI in unit B
- **THEN** the answers are the same as for ids that do not exist (404, "the source or the target CI does not exist",
  "unknown organization"), and nothing changes

#### Scenario: AC3 overseers, administrators, callers without grants and open mode

- **WHEN** an overseer of A and B, an administrator, a caller without grants and a caller with sign-in off list CIs
- **THEN** the overseer sees A and B, the administrator and sign-in off see everything, the caller without grants
  sees the shared organizations only

#### Scenario: AC4 fail closed

- **WHEN** a transaction switches to the role `cairn_scoped` without a scope, or with a forged "every organization"
- **THEN** it sees no row of any table with a policy; `cairn_scoped` is not a superuser, has no BYPASSRLS, cannot log
  in and owns nothing; every view runs with the rights of the caller; every SECURITY DEFINER function is on the
  reviewed list and has a fixed search_path; every table `cairn_scoped` may read has a policy or holds no data of an
  organization

#### Scenario: AC9 history after a move

- **WHEN** a CI of unit B with a relationship to a shared server is moved to unit A, and a product owner of unit A
  reads its history
- **THEN** the relationship versions written while the CI belonged to unit B are not listed, and a relationship
  written after the move is

### Requirement: Masked impact and reports

Impact and the single points of failure SHALL walk the full graph and SHALL show only what the caller may see: the
impacted CIs of other organizations as a count (`hidden`), their ids in a path as null, a single point of failure of
another organization without its name (`single_point_of_failure_hidden`), and "an item of another organization"
instead of a hidden name in a reason, once.

#### Scenario: AC6 impact from the shared infrastructure

- **WHEN** a product owner of unit A asks the impact of a shared server that hosts items of A and B
- **THEN** the items of A are listed, `hidden` counts the items of B, an item of A reached through an item of B has
  null in its path, and the administrator sees every item with no hidden count

### Requirement: Grants and CSV import do not tell what is hidden

`PATCH` and `DELETE /grants/{id}` SHALL answer 403 to a signed-in non-administrator before any lookup. For a scoped
caller, the CSV import SHALL resolve only the organizations the caller may see, an organization whose parent is
hidden starting a path, and SHALL match a CI by class, name and organization (the organization of the row, or else
the organizations the caller may write).

#### Scenario: AC5 grants

- **WHEN** a non-administrator changes or deletes a grant of unit B, or a grant id that does not exist
- **THEN** both answer 403

#### Scenario: AC7 CSV import

- **WHEN** a product owner of unit A imports rows that name the organization of unit B (by name or path), a name of
  unit B without an organization, and a relationship to a CI of unit B
- **THEN** the organization is "unknown organization", as a name that does not exist; the CI name of unit B is a new
  item of A; the relationship row gets the same message as a name that does not exist

#### Scenario: AC10 CSV import of the own and the shared organization

- **WHEN** a product owner of unit A imports rows that name "Alpha Retail" (their organization, under a hidden
  parent) and "IT Shared"
- **THEN** both organizations are found; the row of unit A is created, the row of the shared organization fails on
  the write scope; "Omega Group/Alpha Retail" is "unknown organization"

### Requirement: Plan check

The CI list and the search as a scoped caller SHALL compute the scope once per statement and stay fast on the large
seed.

#### Scenario: AC8 the large seed

- **WHEN** a scoped caller of Demo Finance lists CIs and searches by name on the large seed
- **THEN** the plan computes the policy once (an InitPlan), the total is the number of CIs of their organizations, and
  each statement takes less than 2 seconds
