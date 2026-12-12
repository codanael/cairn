# Views by role: profiles and the navigation by profile

## Why

Steps U1 and U2 of the UX plan. Every person sees the same 31 links in the
side navigation. A security analyst who only reads sees "Identification
rules" and "Jobs"; an application owner looks for the pages of their daily
work among set-up pages. A shorter navigation per role gives the most
relief for the least risk: nothing moves, no page goes away
([ADR 0064](../../../docs/adr/0064-views-by-role.md)).

## What changes

- `ui/src/app/profile.ts`: the UI derives a profile from the roles of the
  person (Editor, Security, Reader, Data care, Administrator), the union
  for several roles, and "Everything" with sign-in off or with no known
  role. A profile only sets defaults; it gives no right and removes none.
- `ui/src/app/nav-items.ts`: each link lists the profiles that see it
  (`docs/design-system/layout.md`). Today's groups and order stay. Until
  later steps "Search" goes with "Configuration items", and "Records to
  review", "Records to link" and "Duplicates" stand for the "To do" page.
- `ui/src/app/ui/side-nav.ts`: the links of the person's profiles; the
  link of the page shown is always there; a switch "All pages" at the
  bottom shows the full navigation. `ui/src/app/ui/prefs.ts` keeps the
  switch only once the person uses it.
- Open mode (sign-in off) is unchanged: every link, no switch.
- First download ("Initial total"): 476.16 kB before, about 479 kB after.

No back end, no migration, no API change.

## Not as planned

- No "Home" and no "To do" link yet (steps U5 and U15).
- The links keep today's groups and order, not the per-profile order of
  section 4.1 of the plan, so the full navigation and the short one read
  the same.
- Tests that sign in with a role and click a link outside their profile
  now fail; the owner decides how to change them.

## Out of scope

The Administration area (U3), Home (U5), the one Items page (U9).
