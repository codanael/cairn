# Delta for api-service

## ADDED Requirements

### Requirement: Rights as data

The database SHALL hold rights as rows (role, class, action, allowed) for the actions `create`, `update`,
`delete`, `link` and `import`. A right on a class SHALL count for its subclasses; for one role the right on the
deepest class SHALL win; no right SHALL mean not allowed; a user SHALL be allowed when any of their roles is. The
read-only roles (`risk-manager`, `rssi`, `it-manager`) SHALL have no rights. The defaults SHALL be: `admin` every
action on every class; `importer` create, update, link and import on every class; `product-owner` create, update,
delete and link on `application`, `application_instance`, `business_service`, `database_instance` and `software`
(and, until the owner decides, create, update, link and import on every class, as in roadmap 1.1).

#### Scenario: AC1 defaults

- **WHEN** the migrations have run
- **THEN** `GET /rights` shows these defaults, the six roles of ADR 0007 (writers are `admin`, `importer` and
  `product-owner`), and a product owner may delete an application but not a server

### Requirement: Checked in the database

With sign-in on, the API SHALL give the caller's roles to the database in the transaction of every write. Triggers
SHALL check every insert, update and delete of a CI (`create`, `update`, `delete`) and of a relationship (`link` on
the class of either end; a change of the ends needs it on the old and the new ends), and raise SQLSTATE `CMD03` with a
plain message when the roles do not allow it. Writes made by another trigger (deleting a CI deletes its relationships)
SHALL NOT be checked again. A transaction without roles (sign-in off, migrations, the worker) SHALL NOT be checked.

#### Scenario: AC2 per role, class and action

- **WHEN** a reader writes anything, an importer deletes a server, a product owner deletes a server, or a role
  with a "no" on `host` and a "yes" on `ci` changes a server
- **THEN** the database refuses with `CMD03`; an admin, a product owner deleting an application, and a transaction
  without roles succeed

### Requirement: 403 for refused writes

The API SHALL answer `CMD03` with 403 and the database's message. The CSV import SHALL report, per row, a class the
caller may not import, create or change (or link, for relationships), and write nothing then.

#### Scenario: AC3 refused write

- **WHEN** a product owner deletes a server through the API, or checks a CSV file with servers after an admin took
  away their import right
- **THEN** the API answers 403 "your roles do not allow deleting items of class Server", and the check lists
  "your roles do not allow importing items of class Server" for the row; an importer imports CIs and relationships

### Requirement: Changing the rights

`GET /rights` SHALL give the actions, roles, classes, stored rights and effective rights, to any role. `PUT /rights`
SHALL replace the stored rights, for administrators only (403 otherwise, checked in the database), refusing unknown
roles, classes or actions, duplicates and rights for read-only roles (422). Each changed right SHALL be kept with its
change set (actor, subject, time, reason) and shown by `GET /rights/history`, newest first. `GET /rights` SHALL give a
`version`; `PUT /rights` SHALL require it and answer 409, writing nothing, when the rights changed since. Two changes
at the same time SHALL run one after the other, so the stored rights never mix two lists.

#### Scenario: AC4 admin edits the matrix

- **WHEN** an importer or a product owner sends `PUT /rights`, then an admin gives the importer `delete` on
  `server`
- **THEN** the first get 403; after the admin's change the importer deletes a server but not a VM, and the history
  holds one change by the admin with the reason

#### Scenario: AC4b changes from an old version

- **WHEN** two admins read the rights and both save, one after the other or at the same time
- **THEN** the first change is saved and the second gets 409 (`CMD04` in the database) and writes nothing

### Requirement: The caller's rights

`GET /me/rights` SHALL give, for every class, the actions the caller's roles allow; with sign-in off, every action.

#### Scenario: AC5 my rights

- **WHEN** a product owner, a risk manager and a user with both `importer` and `product-owner` call it
- **THEN** the product owner may delete applications and not servers, the risk manager may do nothing, and the
  third may do every action on applications

#### Scenario: AC6 sign-in off

- **WHEN** sign-in is off
- **THEN** every write is allowed, `PUT /rights` works, and the existing tests pass unchanged
