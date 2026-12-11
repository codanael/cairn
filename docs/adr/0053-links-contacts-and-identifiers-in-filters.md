# ADR 0053: Links, contacts and identifiers in filters

- Status: proposed
- Date: 2026-12-11

## Context

Roadmap item 6.1, step 2 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 2.1, 2.4, 2.5,
2.8 and 6). The filter engine of
[ADR 0052](0052-one-filter-engine-compiled-in-the-database.md) tests the
fields of an item. People also ask about what is around an item: "servers
that run an application owned by team X", "applications with no instance",
"the host with this serial number". The format of a query is stored later
(saved searches, data quality rules, dashboards), so its new keys are hard
to change once this step ships.

## Decision

Migration 0057 adds three kinds of condition to the `where` of a query
(format version 1 stays: the new keys only add).

### Link tests

`{"rel": "runs_on", "direction": "in", "where": {...}, "link": {...},
"count": {"op": "ge", "value": 2}}` is true when the item has relationships
of the type `rel`:

- `direction` is `out` when the item is the source ("runs on" something)
  and `in` when it is the target ("hosts" something). A symmetric type
  (`connected_to`) looks at both ends and needs no direction.
- `where` is a filter on the item at the other end, with every field and
  group of ADR 0052, and more link and contact tests.
- `link` is a filter on the attributes of the relationship (ADR 0025): only
  `attr:<code>` of that type, in groups.
- Without `count`: at least one such relationship. With `count`: their
  number compared (`eq`, `ne`, `lt`, `le`, `gt`, `ge`) with a whole number
  from 0 to 10,000. "No instance" is `{"not": {"rel": ...}}` or
  `"count": {"op": "eq", "value": 0}`.
  Each side counts up to the number + 1 only (`limit`): that decides every
  operator, and a nested count on an item with thousands of links stops
  early.
- Link tests nest 3 levels deep at most. Groups count along the whole path
  (5 levels deep at most), and every JSON object counts as one of the 50
  conditions.
- The attributes of `where` are looked up in the classes that the rules of
  the type allow at the other end (`cmdb.rel_rule`), with their parents and
  subclasses; when the type has no rule, in every class.
- A linked item of any lifecycle state counts. `include_obsolete` is about
  the items of the answer; a condition on `lifecycle` inside `where` leaves
  out retired linked items.

### Contact tests

`{"contact": "owner", "party": "<id>", "members": true}` is true when that
person or team has that role on the item (`party.ci_contact`). Without
`party`: any contact with this role. With `members` (it needs `party`): a
person who is a member of the team `party` matches too. So "owned by team
X" finds an item whose owner is the team or one of its people. The design
left the direction of `members` open; this one answers the question of the
personas (the demo applications are owned by people, not by teams).

### Identifier fields

`identifier:<kind>` (ADR 0024) is a field like the others, of the kind
`identifier`: operators `eq`, `ne`, `in`, `contains`, `starts_with`,
`ends_with` and `is_set`. `eq`, `ne` and `in` normalize the value of the
query the way the kind does (`cmdb.normalize_identifier`) and compare it
with the stored normalized value, so `Demo-ESX-01.example.` finds
`demo-esx-01.example`. A value the kind cannot normalize (a MAC address
without 12 hex digits, a Git address with no path) is refused. The others
compare parts, case ignored. An item can have several identifiers of a kind:
a test is true when one of them matches; `ne` when none is equal. As a
column, the cell is the list of the values as written (null when there is
none); as a sort key, the smallest normalized value.

### Safety: the rules of ADR 0052 do not change

1. The party, the count and every value inside `where` and `link` are read
   from `$1` by a path the engine builds
   (`$1 #> '{where,and,1,where,count,value}'`).
2. A relationship type is read from `cmdb.rel_type` and written as its id.
   An attribute of a link is read from `cmdb.rel_attr_def`, a contact role
   from `party.contact_role`, a kind of identifier and its way to normalize
   from `cmdb.identifier_kind`; each is written with `format('%L')` as read
   there.
3. Directions, count operators and aliases come from fixed lists. A link
   test gets the alias `r1`, `r2` or `r3` from its depth, which the engine
   counts in the path.
4. Everything is SECURITY INVOKER and runs as the caller. A scoped caller
   sees a relationship only when they see both ends, a contact only when
   they see the item and the person or team, an identifier only when they
   see the item. So a link to an item of another unit never matches and is
   never counted, and the answer says nothing about that item.
5. `tests/test_filter_links.py` sends the hostile set to every new
   position (type codes, directions, counts, roles, parties, kinds of
   identifier, link filters, nested groups in links).

How the text is built: every condition is written for the alias `c`. A link
test opens a subquery on `cmdb.ci_rel` and tests the item at the other end
in an inner subquery that names it `c` again, so the same functions build
`where` at every depth. The attributes of the relationship are tested on
`(select rN.attrs) c(attrs)`.

## Consequences

- "The CMDB as you see it": for a scoped caller, `not` of a link test and a
  `count` see only the relationships they may read (design section 2.5).
  Data quality rules run in the worker, as the owner, and do not have this
  limit.
- The plans on the large seed use the indexes `ci_rel_in`, `ci_rel_out`,
  `ci_contact_party` and `ci_identifier_value`: a 3-level link test takes
  about 5 to 15 milliseconds, as the owner and as a scoped caller
  (`docs/data-access.md`).
- A change of the rules of a relationship type can change which attributes
  a stored `where` of a link resolves; the query then gets a clear error
  ("choose a class" or "there is no attribute").
- "At any depth" stays out of filters (design question 11): the impact and
  dependency walks answer it.
