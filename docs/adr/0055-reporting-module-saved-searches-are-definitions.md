# ADR 0055: The reporting module: saved searches are definitions, results follow the caller

- Status: proposed
- Date: 2026-12-11

Number: the design of phase 6 planned ADR 0053 for this decision. Steps take
the next free number when they merge, so this ADR takes 0055.

## Context

Roadmap item 6.3, step 6 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.0, 3.2 and 6).
People want to keep a search of the filter engine
([ADR 0052](0052-one-filter-engine-compiled-in-the-database.md)), star it,
share it with their team, and let a script or a spreadsheet fetch its items
by URL. The owner decided (design section 7): read-only roles (RSSI, risk
manager, IT manager) may save their own private searches and stars;
sharing with an organization needs a writer of that organization; sharing
with everyone needs an administrator; the export by URL uses the bearer
token only. Some choices are hard to change once searches are stored and
scripts use their addresses.

## Decision

### A new module, `reporting`

Saved searches, stars, and later data quality rules and dashboards, live in
a new module: package `cairn.reporting`, schema `reporting` (migration
0060). The name `audit` is taken by the log of API calls. The module
imports only `cairn.cmdb.api` and `cairn.auth.api`, and in SQL it calls only
what other modules publish: the engine (`cmdb.search_json`,
`cmdb.search_rows`, `cmdb.filter_check`), `cmdb.change_set_info`,
`cmdb.current_change_set`, `party.organization_info`,
`party.organization_name` and the functions of `rights`.

### A saved search is a definition, not data

`reporting.saved_query` stores the query JSON, a name, a description, the
owner and who sees it. Running it (`GET /saved-queries/{code}/items`) or
exporting it (`GET /saved-queries/{code}/export`) runs the engine as the
caller, in one statement that reads the search and runs it. Two people who
open the same shared search see different items and totals, each those
they may read. Sharing a search can reveal only its name, its description,
the name of its owner and the values typed in its filter.

### The owner comes from the change set

The owner of a search or a star is the Keycloak subject of the caller (a
person or a machine client); with sign-in off, the declared actor. The
triggers read it from the change set of the write (`cmdb.change_set_info`),
never from the input. For reads, the policies read the subject that
`rights.set_caller` sets for a scoped caller; the read functions also take
the subject from the API, because row level security lets trusted callers
(an administrator, read isolation off, sign-in off) through. With sign-in
off nobody has an identity: every search is visible and may change, and the
stars are one list, as every item is open then.

### Rights in the database

The trigger `saved_query_0_rules` checks every write (CMD03, 403):

- every role may save a private search and set stars: these are the
  person's own settings, not CMDB data;
- only the owner or an administrator changes or deletes a search;
- `organization`: a role with `rights.user_role.can_write` and write access
  to that organization (`rights.may_write_org`);
- `everyone`: an administrator.

So the same rules hold through the API and by SQL as `cairn_scoped`. In the
API, the writes of these settings carry a new OpenAPI mark,
`x-cairn-own-settings`: every role passes the role check, and the log of
API calls keeps them as writes.

### Row level security on every table

- `saved_query`: the owner; or `everyone`; or `organization` and the
  organization is one the caller reads (`rights.read_orgs()`).
- `favourite`: the owner only; a star needs a search the caller sees.
- `history`: the versions of shared searches (each write while shared, and
  the write that stops sharing or deletes it), each visible as the search
  was in that version. Written by the trigger as the caller: the insert
  policy allows versions of the caller's own searches in the caller's own
  change set, from inside a trigger only (`pg_trigger_depth() > 0`, as
  `catalog.history`): a plain insert cannot forge a version. No SECURITY
  DEFINER function.

### Codes

The server makes the code from the name: lower case, accents removed, words
joined by `-`, 60 characters at most (`linux-servers`), then `-2`, `-3`
while taken. The unique index sees every code, also those of searches the
caller does not see, so a code tells that some search has a similar name,
nothing more. A code never changes: it is the address of the search and of
its export.

### When the model changes

A search that names a field the model no longer has stays stored. The list
and its page mark it `needs_fix` with the error of the engine in words
(`reporting.query_problem`: an error of the engine, or "the saved query
cannot be read" for a stored query the engine cannot read at all). Running
or exporting it answers 422 ("this saved search needs a fix: ..."). A
change of the query fixes it.

### Export by URL

`GET /saved-queries/{code}/export` uses the export of
[ADR 0054](0054-export-streamed-from-one-statement.md) as it is: the same
streaming, limits (100,000 rows, 60 seconds), slots (2 at a time per
process) and file format. A bearer token only (a person's, or a machine
client's with a grant): no link with a secret in the address. A second new
OpenAPI mark, `x-cairn-logged-get`, puts this GET in the log of API calls,
with its path parameter: who exported which search, and when.

## Consequences

- A new SQL dependency of `reporting` on the engine's functions: a change
  of their signature changes this module too.
- A search shared with an organization is read by the readers of that
  organization, also through the shared organizations (`shared_read`):
  sharing with the IT department shares with everyone who reads it.
- A star on a search that stops being shared stays, hidden, and shows again
  if the search is shared again. Deleting a search deletes its stars (a
  foreign key, which row level security does not stop).
- The list checks each search against the model (`cmdb.filter_check`, a
  few milliseconds each); a list has 500 searches at most per page.
- Dashboards (step 11) reuse the owner, the sharing rules and `favourite`
  (a new kind).
