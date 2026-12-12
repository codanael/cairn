# "Me" as a person, and Home

## Why

Steps U4 and U5 of the UX plan. Every person lands on the full item list,
"all 4,812 items", and Cairn cannot name "my items": it does not know which
person of the party module the signed-in user is. The owner decided
(UX plan, question 4) that the role decides Home in this version; a person
adds to it by starring dashboards and saved searches; there is no page
editor ([ADR 0064](../../../docs/adr/0064-views-by-role.md)).

## What changes

- A new endpoint `GET /me/person` (party module, behind `authenticate`
  like every data route, so a user with no role gets 403; Home is not
  open to them) gives `{"person_id": ...}`: the active person whose
  Keycloak subject is the caller's (the rule of the grants). One
  statement, run as the caller (`rights.set_caller`), so read isolation
  and tenancy apply. Null with sign-in off and for a machine client
  (these two read no database), and when no person
  has this subject. `GET /me` does not change: it reads no database, so
  the sign-in never waits on it. Only Home asks `GET /me/person`, when it
  shows the block "My items".
- Migration 0072: `rights.set_caller` sets the caller's person and teams
  (`cairn.parties`) for every signed-in caller, not only with read
  isolation on. The value `me` in a contact test of the filter engine:
  `{"contact": "owner", "party": "me"}` is true when the caller's person
  or one of their teams has the role. A caller with no person finds
  nothing (an empty answer). `members` with `me` is refused (422).
- UI: the page `/home`, loaded on first use (its own chunk of 12.0 kB). A
  person with a role who signs in on the start page lands on Home; a
  sign-in that started on another page goes back there. Sign-in off: the
  item list stays the start page. A link "Home" at the top of the work
  navigation for a person who signed in.
- Home has the blocks of the profile (`ui/src/app/home-blocks.ts`):
  "My items" for a person who signed in (the search where they or one of
  their teams is owner, business owner, technical owner or support team,
  run through the search API: the first 10 items, their number, and a
  link to the search screen with that query; it first asks
  `GET /me/person`, and says why it is empty when the sign-in is linked to
  no person, without a search), starred dashboards
  ("Overview" when none is starred), starred searches, data quality by
  organization (5 rows). No saved search is seeded, so the saved searches
  of each person stay theirs. Each block is its
  own request in a `@defer` block, shows its own error, and says the next
  step when it is empty. The blocks of Security, Editor and Data care come
  with steps U6, U7 and U15; `home-blocks.ts` names their place.
- The condition builder and the sentence of a search name `me` "you or
  one of your teams".
- First download ("Initial total"): 494.12 kB before, 494.80 kB after.

## Not in this change

- "Me" in the contact picker of the condition builder.
- The blocks of steps U6, U7, U15 and U17; the "last week" comparisons.
