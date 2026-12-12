# Administration area

## Why

Step U3 of the UX plan. Set-up pages are spread over three groups of the
navigation ("Feeds" in Security, rules in Sources, the rest in
Administration), and an administrator gets them all in their daily
navigation. "Rights" and "Access" sound the same. Most admin products put
set-up in its own area, with a second navigation
([ADR 0064](../../../docs/adr/0064-views-by-role.md)).

## What changes

- `ui/src/app/admin-items.ts`: the links of the area, in five groups
  (Data model, Sources, Quality, Access, System), each with one line on
  what the page is for, and the profiles that see them: all for
  Administrator and "Everything"; Data care all but the Access group.
- `ui/src/app/ui/side-nav.ts`: the link "Administration" at the bottom of
  the work navigation (Administrator, Data care, "Everything", and with
  "All pages"); the area navigation with "Back to Cairn", the index and
  the groups.
- `ui/src/app/administration.ts`: the index page `/administration`, loaded
  on first use.
- `ui/src/app/nav-items.ts`: `workLinks`: the short work navigation of a
  person who has the area has no set-up page. With sign-in off and with
  "All pages", the work navigation is the full one of today.
- In the area, "Rights" is "Rights by role" and "Access" is "Access by
  organization"; the help of the two pages uses the new names.
- Every page keeps its address and its title.
- First download ("Initial total"): 479.36 kB before, 484.44 kB after.

No back end, no migration, no API change.

## Not as planned

- The full work navigation (sign-in off, "All pages") keeps the old link
  names "Rights" and "Access": old end-to-end tests find the links by
  them. The owner decides whether to rename them there too.
- The index page and the area navigation list the same links on
  `/administration`: the plan asks for both.

## Tests that now fail

An administrator no longer has the set-up pages in the work navigation,
so old tests that sign in as `admin` and click such a link fail, as the
tests of step U2 do for the other roles. The owner decides how to change
them: `tests/test_e2e_api_log.py` (admin), `tests/test_e2e_rights.py`
(admin), `tests/test_e2e_tenancy_grants.py` (admin),
`tests/test_e2e_nav_by_role.py` (`nb-ada`), and the unit spec
`api-log.spec.ts` ("shows the link for admin").

## Out of scope

The new arrangement of the pages themselves (Access as a task, Rights
folded, Data model tabs, Jobs default filter): step U17.
