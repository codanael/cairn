# Delta for api-service

## MODIFIED Requirements

### Requirement: Roles

A read SHALL need one of Cairn's seven roles (`product-owner`, `operator`, `risk-manager`, `rssi`, `it-manager`,
`admin`, `importer`), else 403 (ADR 0007, ADR 0066). `GET /me` SHALL need no role, so the web UI can show
"no access". A write (any method but GET, HEAD, OPTIONS) SHALL need `admin`, `importer`, `product-owner` or `operator`, else 403. Machine clients SHALL get
roles the same way. The server span SHALL carry the subject as
`enduser.id` and no name or email.

#### Scenario: AC4 a reader cannot write

- **WHEN** a user with only `risk-manager`, `rssi` or `it-manager`, or no role, creates, changes or deletes a CI or a
  relationship, imports a CSV file, or runs or turns off a schedule; and a user with none of Cairn's roles reads
- **THEN** the API answers 403, except on `GET /me`, which answers 200 with no roles; a user with any one of the
  seven roles reads; and every operation of the OpenAPI document but `/config`, `/healthz` and `/readyz` has the
  bearer scheme and answers 401 without a token

### Requirement: Rights as data

The database SHALL hold rights as rows (role, class, action, allowed) for the actions `create`, `update`,
`delete`, `link` and `import`. A right on a class SHALL count for its subclasses; for one role the right on the
deepest class SHALL win; no right SHALL mean not allowed; a user SHALL be allowed when any of their roles is. The
read-only roles (`risk-manager`, `rssi`, `it-manager`) SHALL have no rights. The defaults SHALL be: `admin` every
action on every class; `importer` create, update, link and import on every class; `product-owner` every action on
the application side (`application`, `application_instance`, `business_service`, `api`, `component`,
`database_instance`, `database_schema`, `software`, `software_licence`, `container_image`, `ci_group`); `operator`
every action on the infrastructure side (`host`, `cluster`, `container_platform`, `namespace`, `network_device`,
`ip_address`, `subnet`, `storage_device`, `logical_volume`, `file_share`, `location`, `power_device`,
`end_user_device`, `ci_group`) and their subclasses (ADR 0066).

#### Scenario: AC1 defaults

- **WHEN** the migrations have run
- **THEN** `GET /rights` shows these defaults, the seven roles (writers are `admin`, `importer`, `product-owner`
  and `operator`), a product owner may delete an application but may not create or change a server, and an
  operator may create, change and delete a server but may not change an application

## ADDED Requirements

### Requirement: The upgrade keeps rights set by hand

Migration 0078 SHALL set the new defaults only for a right (role, class, action) that has no row in the rights
history: a right an administrator changed by hand SHALL stay as it is. On a database in use (one with change sets)
the changes of the migration SHALL be in the rights history, in a change set of the actor `cairn-migrate` with its
reason; a new database SHALL get them without history (version 0).

#### Scenario: AC3 hand edits are kept

- **WHEN** an administrator took the right of product owners to change every class away and gave it back, and
  denied them the import of applications, and then migration 0078 runs
- **THEN** product owners still change servers and still may not import applications, but no longer create or link
  servers; the rights history holds the changes of `cairn-migrate`
