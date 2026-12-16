# UX plan step U8: one find, with groups, and Ctrl+K

## Why

Idea 7 of the UX plan: the field "Find an item" in the top bar becomes the
one door. A person whose navigation is short (UX plan U2) still needs a
rare page now and then, and a CVE id, a team or a page is often what they
have in mind, not an item.

## What changes

- The suggestions of "Find an item" (`ui/src/app/ui/combobox.ts`, step 9)
  come in groups, in this order: **Items** (by name, `GET /cis?q=`, as
  today), **Vulnerabilities** (a CVE id is offered at once; the start of
  one, like `CVE-2021-4`, asks `GET /vulnerabilities?q=`), **People and
  teams** (`GET /people?q=`, `GET /teams?q=`), **Pages** and **Actions**
  (a static list in the UI, `ui/src/app/find-pages.ts`).
- Pages follow the rights: every link of the navigation and of the
  Administration area whose check passes (the same check as the route:
  the API log for admin and rssi, Import for writers), plus Home and
  Administration. The pages of the person's profile come first, so a rare
  page stays one step away. A profile gives no right and takes none.
- Actions follow the rights: "New item" and "Import a CSV file" (writers),
  "New dashboard" (everyone), "New person" and "New team" (admin,
  importer), "Print this page".
- An accessible grouped listbox (WAI-ARIA APG): the listbox is named
  "Suggestions", each group is a `role="group"` labelled by its heading,
  the focus stays in the field (`aria-activedescendant`), Down and Up go
  through all groups. The polite live region says the count of each kind
  ("2 items, 1 team, 1 page found") and the suggestion Enter opens.
- Enter opens the chosen suggestion. With none chosen, it opens the one
  suggestion whose name is the words typed (an exact item name, page
  name, team name, CVE id); with none or several, the item list searched
  everywhere, as today. A CVE id opens its page
  (`/vulnerabilities/CVE-…`) even before the suggestions are loaded.
- Ctrl+K (Cmd+K) puts the focus on "Find an item" from anywhere, a field
  too (`aria-keyshortcuts`). A key with a modifier is fine for WCAG
  2.1.4; "/" stays opt-in.
- The placeholder says "Find an item, a CVE, a page…"; the label stays
  "Find an item".
- First download ("Initial total"): 494.80 kB before, 495.17 kB after
  (limit 500 kB). The new code is in the chunk of the suggestions.

No back end, no migration, no API change: every search API existed.

## Not as planned

- `tests/test_e2e_topbar.py` names the listbox "Suggestions" (it was
  "Items"): the list now holds more than items, and "Items" is the name
  of its first group. The test finds the group "Items" in it.

## Out of scope

Saved views (idea 8), the organization scope (idea 13).
