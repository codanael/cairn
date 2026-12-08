# Rights per role, class and action

## Why

Roadmap item 1.3 (phase 1, sign-in and roles), gap rows "Profiles (roles)
with rights per class and action" and "Read-only console access". Until now
a writer role (`admin`, `importer`, `product-owner`) could change every
class, and the web UI hid buttons by role only.
[ADR 0013](../../../docs/adr/0013-rights-in-the-database.md) puts the rights
in the database and checks them there.

## What changes

- Migration 0011: schema `rights` with the roles, the actions (`create`,
  `update`, `delete`, `link`, `import`), the rights per role and class (a
  right covers the subclasses; the deepest one wins) and their history.
  Default rights follow ADR 0007.
- `cmdb.begin_change()` takes the caller's roles; triggers on CIs and
  relationships check every write and raise SQLSTATE `CMD03`, which the API
  answers with 403 and a plain message. The CSV import reports refused rows.
  With sign-in off nothing is checked.
- API: `GET /rights` (any role), `PUT /rights` (administrators only),
  `GET /rights/history`, `GET /me/rights`.
- Web UI: a "Rights" page (a matrix per role; administrators change it, the
  others read it, with the recent changes), and buttons on item pages shown
  per class from `GET /me/rights`.

## Out of scope

Ownership of applications by product owners (item 2.4), a log of API calls
(item 1.4), rights on jobs (they keep the writer-role check of ADR 0011), and
narrowing the default rights of product owners to the application side (it
needs the owner's decision, see ADR 0013).
