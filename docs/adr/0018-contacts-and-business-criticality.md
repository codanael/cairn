# ADR 0018: Contacts with a role, and business criticality

- Status: proposed
- Date: 2026-12-09

## Context

Roadmap item 2.3 covers two gaps: "Contacts with a role" (who owns a CI,
which team supports it) and "Business criticality". Item 2.4 (a product
owner changes only the applications they own) and item 5.3 (rank the
vulnerabilities by what they put at risk) need both.

[ADR 0015](0015-people-are-not-cis.md) already says that a contact is a row
`party.ci_contact (ci_id, party_id, role)` in the party module. The tenancy
steps ([ADR 0017](0017-tenancy-every-ci-belongs-to-one-organization.md))
came after it: every query now runs under row level security, and the
SECURITY DEFINER functions are an exact, tested list. This ADR records the
decisions for contacts under those rules, and how criticality is stored.

## Business criticality: a column or an attribute

| Option | For | Against |
| --- | --- | --- |
| A column `cmdb.ci.criticality` on a fixed scale (chosen) | One meaning for every class; a check constraint; an index; the impact walk and the list read it without JSONB. Any CI may have one. | A change of the scale needs a migration. |
| An attribute in `attrs`, declared per class in `attr_def` | No migration; the metamodel already validates it. | It must be declared on each class that needs it; a server and a service could get different scales; the walk reads JSONB; `attrs` is the place for what sources claim, and criticality is a business decision. |

The scale is `critical`, `high`, `medium`, `low`, or none. Cairn shows it
as plain text (no colour, no badge, see `docs/ui-design.md`). Like
`organization`, `criticality` is a fixed column of the CSV import, so it is
refused as the code of an attribute.

### Effective criticality

A server that runs a critical service is critical, even if nobody says so on
the server. The **effective criticality** of a CI is the highest criticality
among the CI itself and the CIs its failure impacts, with the CI that gives
it (the nearest, then by name). It is computed on read
(`cmdb.effective_criticality`), not stored: storing it would need a rewrite
of many rows on every change of a relationship.

- It uses the impact walk of the full graph that read isolation already
  uses (`cmdb.impacted_by_set_full`, depth 50), and only the CIs the caller
  may read count. So the value may differ between callers: a unit does not
  learn that its server runs a critical service of another unit. An
  administrator sees the true value.
- The value is **masked**: for a caller who does not read every
  organization it may be too low. This matters most for the staff of a
  provider (the IT department) with a scope: their server may run a
  critical service of a unit they do not read. So the answer also gives
  `hidden_impacted`, the number of impacted CIs the caller may not read (as
  the `hidden` count of the impact), and the CI page says "Items of other
  organizations are not counted (N)". It names none of them.
- **Ranking of vulnerabilities (roadmap 5.3).** A ranking for the users of a
  unit uses this masked value, so it never tells them about another unit. A
  ranking at the level of the provider (across organizations, for the
  people who patch the servers) must not use it: it must use a trusted
  evaluation of the full graph (a SECURITY DEFINER function or the worker,
  added to the tested list), whose result shows only CIs the reader may
  read, or counts.
- On the large seed (about 5,000 CIs) the walk from a data centre takes
  about 0.3 s and from one server about 20 ms on a laptop. It is read on the
  CI detail only (`GET /cis/{id}/criticality`), never on lists.
- A list filter on the effective value is not built: it would need the walk
  for every row, or a stored value.

## Contacts

- **Roles are data.** `party.contact_role (code, label, sort_order,
  active)`, seeded with owner, business owner, technical owner, support
  team and security contact. An administrator adds one with an insert, like
  a class of the metamodel; a role is never deleted, it becomes inactive.
  There is no API to change the roles yet.
- **A contact is a person or a team**, active, with one role. The same party
  may have several roles on one CI, but each role once. The role of a
  contact may change; it never moves to another CI or party.
  It is removed with a soft delete; its history stays in `party.history`
  (entity `ci_contact`), with the change set of the request.
- **No foreign key across modules.** The party module has no foreign key to
  the cmdb module (a test checks it), as `cmdb.ci.org_id` has none to the
  party module. `ci_contact.ci_id` is checked by a trigger through a function
  the cmdb module publishes (`cmdb.check_contact_change`), and read through
  the view `cmdb.ci_info`. CIs are never deleted for real, so a contact never
  loses its CI.
- **Rights.** Changing the contacts of a CI is changing the CI: the class
  right `update` ([ADR 0013](0013-rights-in-the-database.md)) and write
  scope on the organization of the CI (ADR 0017, step 2). A CI that is
  deleted keeps its contacts, and they cannot change.
- **Changes at the same time.** The checks lock the CI and the person or
  team (`select ... for share`) until the end of the transaction. A delete
  of the CI or a deactivation of the person that runs at the same time waits,
  or, if it came first, is seen: no contact is added to a deleted CI or an
  inactive person.
- **Read isolation.** A contact is visible when its CI and its person or team
  are visible. No new SECURITY DEFINER function is added: the checks run as
  the caller, so a hidden CI or party is "unknown", as an id that does not
  exist.
- **Provider teams.** A team of the IT department may support an application
  of a business unit. Under read isolation the users of that unit see the
  contact only if they can see the team: put the provider teams in an
  organization marked `shared_read` (the demo puts its Linux and Database
  teams in Demo Infrastructure). A team the unit cannot see cannot be added
  by a user of that unit; an administrator can add it, and the unit then
  does not see that contact.
- **Owned items.** `GET /people/{id}/contacts` and `GET /teams/{id}/contacts`
  list the CIs where the person or the team has a role (with
  `include_teams`, also through the active teams of the person). Item 2.4
  will build "the applications I own" on this.

## Consequences

- The CI read and write models carry `criticality`; the list filters on it.
- The CSV import takes an optional `criticality` column. An `owner` column
  is not built: it would write to the party module from the CI import, and
  must match a person or a team by name.
- `party.history` holds a third entity, `ci_contact`. Its organizations are
  the owner of the CI and the organization of the person or team when the
  version was written.
- The roles of item 2.4 ("owner" gives write access) are not decided here.
