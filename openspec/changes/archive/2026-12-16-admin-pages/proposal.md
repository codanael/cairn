# UX plan step U17: the Administration pages

## Why

Sections 4.2, 5.1 and 5.7 of the UX plan. The set-up pages show everything at
once: Access by organization starts with two switches and puts the form to
give access at the bottom; Rights by role lists every class of every role;
the data model page is one long page of five parts; Jobs lists every job,
most of them done. An administrator wants the task first and the problems
first.

## What changes

- Access by organization opens on the task "Give access": 1. who (a person,
  a team or a machine client), 2. the organization, 3. the level (read, write,
  overseer), each level with one line. The table of grants, the overseers and
  the history follow. The two switches are in a part "Set-up", each with its
  state ("Check of changes: off").
- Rights by role: the matrix stays. The classes are folded to the top level;
  a button opens a class to show the classes under it; "Open all classes".
  A cell that keeps the right of the class above is shown quietly. Saving
  still saves every right, folded or not.
- Data model: five tabs in the address (`?tab=classes|attributes|types|rules|
  changes`): Classes (the tree left, the chosen class right, with its
  lifecycle rules), Attributes and Relationship rules (of the chosen class,
  with the tree), Relationship types, Recent changes. Each "Add" button is in
  its tab. Old links hold: `?class=` opens Classes; an old fragment
  (`#rel-types`, `#changes`, `#attributes`, `#rules`) opens its tab.
- Jobs: `GET /jobs?attention=true` gives the jobs that failed or are late
  (waiting 10 minutes past their start time, or running with no heartbeat for
  2 minutes); each job says whether it is `late`. The page opens on "Failed
  or late" for an administrator and Data care, in the address
  (`?state=attention`, `?state=all`); "Show all jobs" is one click away.
- API log: `GET /audit/calls?ci_id=` gives the calls whose address names one
  item. The Activity tab of an item page links to them ("API calls on this
  item") for those who may read the log (`/api-log?ci=`).
- Home of an administrator, "Platform": the switches of access by
  organization that are off, with a link to the set-up.
- Migration 0076: two partial indexes, for the two new filters.

## Out of scope

- "People with a role but no grant" on the Home: Cairn knows the roles only
  from the sign-in token, so no read can list those people.
