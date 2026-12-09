# ADR 0023: Identifiers, uniqueness rules and a duplicates report

- Status: proposed
- Date: 2026-12-09

## Context

Roadmap item 3.3 asks for the identifiers of an item (`ci_identifier`, see
principle 5 of [the data model](../data-model.md)), rules that keep a value
unique, and a report of items that may be the same thing. Reconciliation
(phase 4) will match incoming records on these identifiers, so the table and
its normalized values must be right before it. Four choices are hard to
change later: how values are normalized, how a rule is enforced without a
race, what a refusal may say about items the caller cannot read
([ADR 0017](0017-tenancy-every-ci-belongs-to-one-organization.md)), and how
duplicates are found.

## Decision

- **One row per identifier.** `cmdb.ci_identifier` (migration 0022) holds the
  kind, the value as given (trimmed), its normalized value and an optional
  source (such as `csv` or a connector name). An item has a value of a kind at
  most once (by normalized value). The kinds are data in
  `cmdb.identifier_kind`, each with a normalization: `upper` (serial number,
  asset tag), `lower` (SMBIOS UUID), `fqdn` (host name: lower case, no
  trailing dot), `mac` (12 hex digits written `aa:bb:cc:dd:ee:ff`) or `exact`
  (cloud resource id, external key). `cmdb.normalize_identifier` is an
  immutable SQL function; a value it cannot normalize is refused with CMD01.
  Identifiers are written with their item: `identifiers` in `POST /cis` and
  `PATCH /cis/{id}` (the full list, in the same statement), or one by one with
  `POST` and `DELETE /cis/{id}/identifiers`. The same rights as a change of
  the item apply, checked by a trigger (class right `update`, write scope);
  each change has a version in `cmdb.ci_identifier_history`, shown in the
  history of the item. A change of identifiers also gives the item a new
  `row_version` (once per request), so a client that sends a full list it
  read before someone else changed it gets 409, not a lost update. A CSV
  file gives identifiers in `identifier:<kind>` columns.
- **Rules are data, enforced by a key table.** An administrator adds a rule
  (`cmdb.uniqueness_rule`) on a class and its subclasses, on an identifier
  kind or on an attribute (`name` is the name of the item; boolean, JSON and
  long-text attributes are refused), with the scope `global` or
  `organization`. Attribute values compare without case and outer spaces; a
  MAC address as the `mac` kind writes it, a number without its trailing
  zeros. Each live item holds one row per rule and value in
  `cmdb.ci_unique_key`, whose primary key `(rule, scope organization, value)`
  makes the database refuse a second holder. Triggers on `ci` and
  `ci_identifier` keep the keys in step with `insert ... on conflict do
  nothing`, which waits for a concurrent writer of the same value, so two
  transactions can never both win; a deleted item gives its keys back.
  A partial unique index per rule was the other choice: it needs DDL for each
  rule and cannot span the identifier and the item tables. A rule is added
  only when no two live items share a value; otherwise the message names a
  few of them (the administrator reads every item). Adding a rule locks
  `ci` and `ci_identifier` in share mode while it fills the keys, as in
  [ADR 0020](0020-metamodel-changes-through-the-api.md); every writer of
  identifiers locks `ci` before `ci_identifier`, so the two cannot wait for
  each other. A write locks the rules of its class (`for key share`), so a
  rule deleted at the same time is either gone or waits for the write. Only
  the triggers write keys (the policies of `cairn_scoped` check
  `pg_trigger_depth()`). A rule never changes; it is removed and added
  again, with its history in `cmdb.uniqueness_rule_history`.
- **A refusal names only what the caller may read.** A value used already
  raises CMD05 (409) with the field, the value and the class. It names the
  holder when the caller may read it (the name is read as the caller, so
  row level security decides) and says "another item" otherwise. The key
  table is read through the policies of the item, but `on conflict` sees
  every row, so the rule holds across organizations.
- **Duplicates are pairs, read as the caller.** `GET /reports/duplicates`
  lists pairs of live items that share a normalized identifier, or that are of
  the same class, have the same digits in their name and have the same name
  once case and punctuation are removed, or a very similar one (`pg_trgm`
  similarity 0.8 or more; the extension is there since migration 0006). Items
  that share an identifier, or the same name, are paired with the oldest of
  them, not with each other, so a value on 50 items gives 49 pairs. Only
  items the caller may read are compared. A group of names (same class and
  digits) of at most 50 items compares every pair. A larger group first keeps
  candidate pairs with a prefix filter: the similarity is the share of common
  trigrams, so two names at 0.8 or more share one of the few rarest trigrams
  of each; only candidates are compared. The trigram index of migration 0006
  was the other choice: its operator `%` is not leakproof, so row level
  security keeps it from the index for a scoped caller, and one index lookup
  per name was slower (2.6 seconds for 2,000 names as the owner). One
  statement, about 80 milliseconds on the large seed, about 200 milliseconds
  for a class of 2,000 names without digits (12.7 seconds before).

## Consequences

- Every write of an item of a class with a rule pays for a trigger that
  computes and checks its keys (about 0.5 milliseconds on the large seed);
  an item of a class without a rule pays one lookup.
- With a global rule, a writer of one organization learns that a value is
  used by an item of another one, but not which item. A per-organization rule
  avoids that, and allows the same value in two organizations.
- The dry run of a CSV import checks the values of every rule (identifiers,
  names and attributes, a new item without an organization in the default
  one) against the items the caller may read and within the file; a value
  held by a hidden item is refused when the import is applied (409).
- A change of identifiers writes a version of the item with an empty diff
  (to raise its `row_version`); the history of the API leaves it out and
  shows the identifier versions.
- The comparison of names stays near linear, unless many names of a group
  are truly alike: then the pairs themselves are many, as the answer must
  list them.
- Changing the type of an attribute that has a rule leaves its keys in the
  old form until each item is written again.
- Reconciliation (roadmap 4.1) reads `ci_identifier`; whether a kind is
  reliable enough to match on is its own decision, not part of this one.
