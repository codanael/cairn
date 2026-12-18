# ADR 0013: Rights per role, class and action, checked in the database

- Status: proposed
- Date: 2026-12-08

## Context

[ADR 0007](0007-authentication.md) gives Cairn six roles, and
[ADR 0011](0011-bearer-token-checks.md) lets the API refuse every write of the
read-only roles. Roadmap item 1.3 asks for more: rights per role, per class
and per action, that an administrator can change, and that every write path
obeys (the API, the CSV import, and later the reconciliation). The roadmap
says "Rights in the database: each request tells PostgreSQL the actor and
roles; write functions check them and fail with one error code that the API
turns into 403."

| Option | For | Against |
|---|---|---|
| Rights as data, checked by triggers (chosen) | One check for every write path, set-based imports included. The rights follow the class tree (`ltree`), like attributes and relationship rules. | The database needs the caller's roles: one more parameter on the first statement of a write. |
| Checks in Python before each write | Simple for one CI. | Every write path must remember it; a CSV import of 5,000 rows would need the classes in Python. |
| PostgreSQL row-level security with a database role per Cairn role | Built into PostgreSQL. | Needs `SET ROLE` per request on pooled connections, grants per role, and policies per table; hard to show and edit as a matrix. |

## Decision

- **Rights are data** in the schema `rights` (owned by the cmdb module):
  `rights.class_right (role, class, action, allowed)`. The actions are
  `create`, `update`, `delete`, `link` and `import`. A right on a class covers
  its subclasses. For one role, the right on the deepest class counts (so a
  "no" on `host` wins over a "yes" on `ci`); with no right at all, the answer
  is no. A user may do an action when any of their roles may.
- **Read-only roles have no rights.** `risk-manager`, `rssi` and `it-manager`
  read everything and change nothing; the API keeps refusing their writes
  before the database (ADR 0011), and the table refuses rights for them.
- **The request tells PostgreSQL the roles.** With sign-in on, the API passes
  the caller's roles to `cmdb.begin_change()`, the first statement of every
  write, which stores them as a JSON array in the transaction setting
  `cairn.roles` (`set_config(..., true)`: a pooled connection forgets it at
  the end of the transaction). A CSV check that writes nothing has no change
  set, so it calls `rights.set_roles()` first. The request still runs one
  statement of its own (docs/data-access.md rule 2).
- **Triggers check every write.** A `before` trigger on `cmdb.ci` checks
  `create`, `update` or `delete`; one on `cmdb.ci_rel` checks `link` on the
  class of either end, so a product owner can place their application
  instance on a server; a change of the ends needs it on the old ends too.
  Writes made by another trigger are not checked again: deleting a CI
  soft-deletes its relationships, and the delete was checked. A refused write raises SQLSTATE `CMD03` with a plain
  message ("your roles do not allow deleting items of class Server"); the API
  answers 403 with that message. The CSV import reports a refused row as a row
  error (`import` and `create` or `update` on the class; `import` and `link`
  on either end for relationships), so the check shows it before anything is
  written.
- **No roles, no check.** Without `cairn.roles` (sign-in off, migrations, the
  demo loader, the worker, a DBA in `psql`), nothing is checked: these
  callers are trusted. An empty list means a user with no role, who may do
  nothing.
- **Only an administrator changes the rights** (`PUT /rights`, checked in
  the database too). Each change is a row of `rights.class_right_history`
  with its change set: who, when, why. The id of the latest row is the
  `version` of the rights: `PUT /rights` sends the version it read and gets
  409 if it is stale; a table lock makes two changes at the same time run
  one after the other.
- **Defaults** (migration 0011): `admin` everything on every class;
  `importer` create, update, link and import on every class; `product-owner`
  create, update, delete and link on `application`, `application_instance`,
  `business_service`, `database_instance` and `software`. Until the owner
  decides, product owners also keep create, update, link and import on every
  class, as in roadmap 1.1, because tests of 1.1 that cannot change rely on
  it. (Update: the owner decided; ADR 0066 and migration 0078 remove these
  rights and add the role `operator` for the infrastructure classes.) An administrator removes these rights on the root class in the Rights
  page to leave only the application side. Ownership (roadmap 2.4) narrows
  product owners further.

## Consequences

- Every write through the API costs a few index lookups in small tables per
  row; with sign-in off the cost is one `current_setting` call.
- A new write path (reconciliation, jobs on behalf of a user) must open its
  change set with the roles, or it is trusted.
- `GET /me/rights` gives the actions per class, so the web UI hides buttons
  per class. The API still decides.
- The rights cannot express "only the items I own": that is item 2.4.
