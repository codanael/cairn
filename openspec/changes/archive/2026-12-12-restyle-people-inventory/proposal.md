# UI overhaul, step 6 part A: People and Inventory pages

## Why

Step 6 of 9 of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
The item list, the item page and the forms already use the design system.
The pages of organizations, teams and people, and the Inventory pages,
still look like the old app. People move between these pages all day, so
they should look and work the same way.

## What changes

- People: the organizations tree, an organization, its form; the lists of
  teams and people; a team and its form; a person and their form; "Owned
  items" and "History" on these pages (`organizations.ts`,
  `organization-detail.ts`, `organization-form.ts`, `party-lists.ts`,
  `team-detail.ts`, `team-form.ts`, `person-detail.ts`, `person-form.ts`,
  `party-contacts.ts`, `party-history.ts`).
- Inventory: Locations, Software (the packages and one package), Product
  models and their form, "Items past or near the end of support",
  Possible duplicates, Deleted items, Templates and their form
  (`locations.ts`, `software.ts`, `product-models.ts`,
  `product-model-form.ts`, `end-of-support.ts`, `duplicates.ts`,
  `deleted-items.ts`, `templates.ts`).
- Each page has the page header (one `h1`, the meta line, the actions with
  the primary one last). Lists have the table toolbar (count, row height),
  the data table in its region and the pages. Detail pages (organization,
  team, person) have the section navigation and two columns: the key
  facts in the side column, the sections in the main column. Forms use
  the fields, sections and sticky action bar of step 5. Messages, loading
  and status marks (end of support, organization, criticality, "Needs a
  fix") come from the shared parts.
- New shared part `ui/tree.ts`: the style of a tree view (`ul[appTree]`)
  and the toggle of a branch (`span[appTreeToggle]`, a chevron). The page
  keeps its own `role="tree"`, items, names and keys.
- `ui/breadcrumb.ts` takes a name (`label`), so the organization page
  keeps its navigation "Belongs to".
- `styles.css` loses the old rules of the tree and of `.crumbs`, which no
  page uses any more.
- First download ("Initial total" of `npm run build`): 467.12 kB before,
  466.76 kB after. These pages load on first use.

No back end, no migration, no API change. Every name, role, id and text
that tests use stays: tree roles and the name "Locations", the navigation
"Belongs to", "Find by name", the status messages, the `h1` of each page,
`#versions`, `#installs`, `#packages`, `#duplicates`, `#deleted-items`,
`td.eol-ended`, `.filters`.

## Not as planned

- The paging of "Items past or near the end of support" and of "Possible
  duplicates" stays as buttons: these pages do not keep the page in the
  address.
- The confirm blocks (deactivate, delete) stay inline; they move to a
  dialog in step 8.

## Out of scope

The Administration pages (the other half of step 6), the pages of
step 7, dialogs (step 8).
