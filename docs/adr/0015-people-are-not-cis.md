# ADR 0015: People are not CIs: the party module

- Status: proposed
- Date: 2026-12-08

## Context

Roadmap items 2.1 and 2.2 add organizations (as a tree), teams and people,
with a manager. Item 2.3 will then put contacts with a role on CIs (owner,
support team), and item 2.4 lets a product owner change only the
applications they own. The roadmap already says "People are not CIs": they
have no lifecycle and no impact, and they are personal data. Three questions
are left: how to store them, how to keep their history, and who may change
them.

| Option | For | Against |
|---|---|---|
| A `party` module with its own schema and one table for the three kinds (chosen) | One foreign key for a contact that is a person or a team (`party.ci_contact (ci_id, party_id, role)` in item 2.3). Personal data stays out of the CI tables, the impact walk and the CI search. | A few columns are used by one kind only (email for a person); check constraints guard them. |
| One table per kind | Each table has only its own columns. | A contact needs two nullable foreign keys, or a table per kind of contact. |
| Organizations, teams and people as CI classes | History, search and the UI come for free. | Against the roadmap: people would get a lifecycle, be in impact and in CI exports, and CI rights would apply to personal data. |

## Decision

- **Module `party`, schema `party`** (migration 0013). `party.party` holds
  organizations, teams and people (`kind`), with a name, an `external_id`
  for the LDAP import (item 4.5), `active`, timestamps and `row_version`.
  `parent_id` is the organization a party belongs to: the parent of an
  organization (the tree), the organization of a team (required) or of a
  person (optional). A person may also have a `manager_id` (a person), an
  email, a directory account (`username`, AD / LDAP) and a
  `keycloak_subject`, to map a signed-in user to a person later (item 2.4).
  Nothing else about people is stored.
- **Memberships** are rows of `party.team_member (team, person, role)`, the
  role being `member` or `lead`.
- **The tree is checked in the database.** A trigger refuses an
  organization under itself or under one of its sub-organizations, and a
  person managed, directly or not, by someone they manage. The check takes a
  transaction advisory lock, so two moves at the same time cannot build a
  cycle together. A move of an organization takes that lock before it reads
  the new parent, and takes no row lock on it, so two opposite moves run one
  after the other (one sees the cycle) and never deadlock. Deactivating an
  organization takes the same lock before it looks for active parties
  under it. `parent_id` with a recursive query is enough for a few
  hundred organizations; `ltree` would need every path of a subtree
  rewritten on each move.
- **Deactivate, never delete.** `DELETE` sets `active` to false; `PATCH`
  with `active: true` brings it back. An organization with active parties
  under it cannot be deactivated, and nothing new can be placed under an
  inactive party. Removing a member deletes the membership row; its history
  stays.
- **History reuses the change set of the cmdb module**
  ([data-access.md](../data-access.md) rule 11). Every write opens its
  transaction with `cmdb.begin_change()` through `cairn.cmdb.api.session`
  and `change_of`, as CIs do; triggers write each version to
  `party.history` (snapshot and diff) with that change set: who, when, why,
  ticket and origin, and the request id that the log of API calls
  (ADR 0014) also has. A history table with its own actor columns would
  copy the change set and would not match the API log or a future request
  that changes CIs and contacts in one transaction.
  [ADR 0003](0003-modular-monolith-sql-first.md) allows no foreign key
  across modules except to the CI supertable, so
  `party.history.change_set_id` has no foreign key to `cmdb.change_set`,
  as `audit.api_call.change_set_id` (migration 0012). The party module
  reads change sets only through the view `cmdb.change_set_info`, which
  the cmdb module publishes for other modules (created in migration 0013,
  in a section owned by the cmdb module). The view is part of the public
  interface of the cmdb module: its columns only grow.
- **The transaction helper is shared through `cairn.cmdb.api`.** The cmdb
  module re-exports `session`, `Change`, `json_param` and `change_of` in
  its public interface, so the party module opens its transactions and
  change sets the same way as CIs, and maps database errors to the same
  HTTP answers, without importing cmdb internals. If the change set moves
  to its own module later, these names move with it.
- **Rights: `admin` and `importer` write, every Cairn role reads.** The
  rights of [ADR 0013](0013-rights-in-the-database.md) are per CI class, and
  parties have no class, so they do not fit. People data is managed by
  administrators, and later by the LDAP import (a machine client with the
  `importer` role). A trigger on both tables reads the roles of the
  transaction (`cairn.roles`, set by `cmdb.begin_change()`) and raises
  `CMD03` (403) for any other role. As in ADR 0013, a transaction without
  roles (sign-in off, migrations, the demo loader) is trusted. The API
  still refuses writes of read-only roles first (ADR 0011).
- **Personal data stays out of telemetry.** Spans, metrics and logs carry
  operation names only; database error messages name no party; the log of
  API calls keeps ids from the path, never bodies or query strings (so a
  search by name is not kept).

## Consequences

- Item 2.3 adds `party.ci_contact (ci_id references cmdb.ci, party_id
  references party.party, role)`, with its history in `party.history`.
  Update: `ci_id` has no foreign key across modules; a trigger checks it
  ([ADR 0018](0018-contacts-and-business-criticality.md)).
- Item 2.4 maps a signed-in user to a person by `keycloak_subject` (or
  `username`), then to the teams they are in.
- Erasing a person on request (GDPR) is not built: it needs a function that
  also blanks their history snapshots. Until then a person is deactivated.
- The UI shows write actions on these pages to `admin` and `importer` only;
  `GET /me/rights` does not cover parties.
