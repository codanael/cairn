# Contacts with a role on a CI, and business criticality

## Why

Roadmap phase 2, item 2.3, closes two gaps: "Contacts with a role" (who owns
a CI, which team supports it) and "Business criticality". Item 2.4 (a product
owner changes only what they own) and item 5.3 (rank vulnerabilities by
business impact) need both. Decisions in
[ADR 0018](../../../docs/adr/0018-contacts-and-business-criticality.md).

## What changes

- Migration 0017:
  - `cmdb.ci.criticality` (critical, high, medium, low, or none), refused
    as an attribute code, written by the CSV import.
  - `cmdb.effective_criticality`: the highest criticality among the CI and
    the CIs its failure impacts, counting only what the caller may read.
  - `party.contact_role` (roles as data) and `party.ci_contact` (a person or
    a team, a role, a soft delete), with its history in `party.history`.
  - The contact checks run as the caller: the CI must exist, and the caller
    needs the class right `update` and write scope on its organization.
  - Row level security: a contact is visible when its CI and its party are.
  - No new SECURITY DEFINER function and no foreign key across modules.
- API:
  - `criticality` on CI read, create, update and list items, and a list
    filter `criticality`.
  - `GET /cis/{id}/criticality` gives the effective criticality and the CI
    it comes from.
  - `GET /contact-roles`.
  - `GET/POST /cis/{id}/contacts`, `PATCH/DELETE
    /cis/{id}/contacts/{contact_id}` and `GET /cis/{id}/contacts/history`.
  - `GET /people/{id}/contacts` (with `include_teams`) and
    `GET /teams/{id}/contacts`, both with a `role` filter.
- CSV import: an optional `criticality` column.
- Web UI:
  - a Contacts section and the criticality (own and effective) on the item
    page, with contact changes in its history
  - a criticality field on the form
  - a criticality filter and column on the list
  - "Owned items" on the person and team pages
- Demo data and the large seed get criticalities. The demo data also gets
  contacts.

## Out of scope

- An API or screens to change the contact roles (an insert, as for the
  metamodel).
- An `owner` column in the CSV import.
- A list filter on the effective criticality.
- Write rights given by a contact role (item 2.4).
