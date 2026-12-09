# Delta for cmdb-core

## ADDED Requirements

### Requirement: Every CI belongs to one organization

Every CI SHALL have exactly one owner organization (`org_id`), an active organization of the party tree. A CI
written without an owner SHALL get the default organization; when none is set, an active root organization named
"IT department" SHALL become the default, created when it does not exist. The database SHALL refuse an unknown
owner, a team or a person as owner, and an inactive organization, when a CI is created, moved or restored, and SHALL
refuse to remove the owner. The reference SHALL be checked through functions the two modules publish, with no
foreign key across modules (ADR 0003). Existing CIs SHALL get the default organization when the migration runs.

#### Scenario: AC1 default organization

- **WHEN** a CI is created through the API or in SQL without an organization, on a database with no organization
- **THEN** it belongs to a new root organization "IT department", created once and written in the party history;
  a product owner creating the first CI also gets it; an existing active root "IT department" is reused; CIs that
  existed before the migration belong to it, without a new version

#### Scenario: AC2 an active organization is required

- **WHEN** a CI is created or moved with an unknown id, a team, or an inactive organization, or its owner is set to
  null in SQL
- **THEN** the API answers 422 with a plain message ("unknown organization", "the organization is inactive") and the
  database raises CMD01

### Requirement: History of the owner

A change of owner SHALL be a new version of the CI, with `org_id` in its snapshot and diff and the change set of the
request. `GET /cis/{id}/history` SHALL name the organizations whose ids are in a diff (`refs`).

#### Scenario: AC3 a move

- **WHEN** a CI moves from Sales to Retail with a reason
- **THEN** the history has a version with diff `org_id: [Sales, Retail]`, both names in `refs`, and the reason

### Requirement: Organizations that own CIs stay

An organization that owns live CIs, or that is the default owner, SHALL NOT be deactivated; an organization that
owns any CI, deleted ones included, or is the default SHALL NOT be deleted.

#### Scenario: AC4 deactivation refused

- **WHEN** an admin deactivates an organization that owns a CI, then after moving the CI away; and deactivates the
  default organization
- **THEN** the first and the last are refused with 422 and a plain message; the second works

### Requirement: CSV import with an organization

The CI import SHALL take an optional `organization` column: the name of an active organization, or its path from
the root separated by `/` (spaces and case ignored). An empty cell SHALL keep the owner of an existing CI and give a
new one the default organization. An unknown name and a name that several active organizations share SHALL be row
errors; the message for an ambiguous name SHALL list the paths of the matching organizations, with their names as
written. A row that only moves a CI SHALL be an update. Files without the column SHALL work as before. `organization`
SHALL be refused as the code of an attribute (a check on `cmdb.attr_def`); a database that already has such an
attribute SHALL not take the migration, with a message that says why.

#### Scenario: AC5 CSV

- **WHEN** a file names organizations by name, by path, not at all, by an ambiguous name and by an unknown name
- **THEN** the first three rows are created in the right organizations; the last two are errors that say why

#### Scenario: AC10 an ambiguous name lists the paths

- **WHEN** a row names "shop" and two active organizations are "Group/Retail/Shop" and "Holding Nord/SHOP"
- **THEN** the row error is `2 active organizations are named "shop": give its path from the root:
  "Group/Retail/Shop" or "Holding Nord/SHOP"`

#### Scenario: AC11 writers at the same time

- **WHEN** two first CIs without an organization are written at the same time; or an organization is deactivated
  while a CI is added to it, in either order; or a deleted CI of an inactive organization is restored
- **THEN** both CIs get the same default organization (one organization, one setting); the deactivation and the new
  CI never both succeed (the loser gets CMD01); the restore is refused with CMD01

### Requirement: List by organization

`GET /cis` SHALL give each CI's `organization_id` and `organization_name`, and SHALL filter by `organization`, with
its sub-organizations at any depth when `include_sub_organizations` is true. An unknown organization SHALL be 422.

#### Scenario: AC6 filter

- **WHEN** CIs belong to Group, Retail (under Group) and Shops (under Retail)
- **THEN** `organization=Retail` gives the Retail CI only; with `include_sub_organizations=true` the Retail and Shops
  CIs; an unknown organization is 422

### Requirement: Demo data with tenants

The demo data SHALL spread its CIs over business units (Demo Commerce, Demo Energy, Demo Finance, Demo Health) and
the IT department (Demo IT, whose Demo Infrastructure owns the shared infrastructure, marked `shared_read`), and make
Demo IT the default organization. The large seed SHALL do the same.

#### Scenario: AC7 demo

- **WHEN** the demo data is loaded
- **THEN** its CIs belong to Demo Commerce, Demo Finance, Demo Health and Demo Infrastructure, and Demo IT is the
  default organization
