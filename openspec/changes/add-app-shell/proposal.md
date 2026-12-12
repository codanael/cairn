# UI overhaul, step 2: the app shell

## Why

The navigation was one long line of 23 links in the header. With the
design system ([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md))
the shell gets a side navigation in groups and a top bar, as drawn in
`docs/design-screens/` (group 2A). This is step 2 of 9.

## What changes

- `ui/src/app/app.ts`: skip link, `div.c-shell` with the side navigation
  (`nav` "Main", only when the person may see the pages), the top bar
  (`header.top.c-topbar`) and `main#content`. The page wrapper stays a
  direct child of `main`.
- `ui/src/app/nav-items.ts`: every link, its group and the routes under it.
  `ui/src/app/ui/side-nav.ts`: groups that open and close (a closed group
  is kept by `prefs.ts`, only when the person closes or opens one); the
  group of the current page is always open; `aria-current="page"` also on
  the pages under a link.
- `ui/src/app/ui/top-bar.ts`: the button "Navigation", "Find an item" (Enter opens `/?in=everywhere&q=<words>`), name, roles and "Sign out".
- Below 1024 px the navigation is an overlay; Escape closes it.
- Links that the navigation now has leave the pages: the "See also" lines of
  Sources, Sync runs, Records to link and Which source wins.
- Sign-in pages and "Page not found" restyled, same titles, texts and
  buttons. Print hides the navigation and the top bar. `main` has no 70rem
  limit; pages not moved yet keep 70rem, left aligned.

No back end, no migration, no API change.

## Not as planned

"Deleted items" is not a navigation link: `ui/src/app/lifecycle.spec.ts`
finds it on the item list, and `tests/test_e2e_lifecycle.py` clicks it
without a scope, so it cannot be on both. It stays on the list, and the
list is the current link on `/deleted`.

## No key shortcut yet

The plan had the key `/` to focus "Find an item". A shortcut of one
character needs a way to turn it off (WCAG 2.2, 2.1.4, level A), and the
"Display" menu that can hold that switch comes in step 9. So step 9 adds the
shortcut together with its switch.

## Out of scope

Search suggestions, the "Display" menu, the past-date control (step 9);
the organization scope (later).
