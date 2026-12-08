# Organizations, teams and people

## Why

Roadmap items 2.1 and 2.2 (phase 2, owners and impact on screen), gap rows
"Organizations", "Hierarchical keys (tree view)" and "People and teams". Cairn
must answer "who owns this?", so it needs the parties that can own things.
[ADR 0015](../../../docs/adr/0015-people-are-not-cis.md) keeps them out of the
CI tables: people are not CIs.

## What changes

- Migration 0013: schema `party` with organizations (a tree), teams, people
  (manager, email, directory account, Keycloak subject), team memberships
  (member or lead) and their history, written with the cmdb change set.
  Triggers refuse cycles and inactive references, and let only `admin` and
  `importer` write.
- API: create, read, change and deactivate organizations, teams and people;
  the organization tree; search people and teams by name; add, change and
  remove members; the history of a party. 409 on a stale `row_version`.
- Web UI: Organizations (a keyboard-accessible tree), Teams and People pages,
  detail pages with history, forms, and member changes on the team page.
  Write actions only for `admin` and `importer`.
- Demo data: a few fictional organizations, teams and people.

## Out of scope

Contacts on CIs (item 2.3), ownership rights (item 2.4), the LDAP import
(item 4.5), erasing a person's data on request, and rights per role on
parties beyond "admin and importer write".
