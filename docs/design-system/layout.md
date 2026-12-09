# Layout

Desktop first, designed for 1280 to 1920 px, fully usable at 1024 px, simplified below 1024 px for tablets.

## App shell

- **Side navigation** (`c-sidenav`, `sidenav-width` 248 px, `bg-app`): the mark and "Cairn" at the top, aligned with the top bar; groups below; nothing at the bottom but rare links (Help, About). `panel-left` in the top bar hides it; Cairn remembers the choice.
- **Top bar** (`c-topbar`, `topbar-height` 48 px, sticky): hide-navigation button, global search (combobox, `/` to focus, up to 560 px wide), then on the right the organization scope and the user menu.
- **Page** (`c-main`): an optional banner, then `c-page` with the page header and content.

### Navigation groups

Group names are nouns people use; pages inside are sorted by how often they are used, not alphabetically. Group headings collapse; the group holding the current page is always open.

| Group | Pages |
| --- | --- |
| (no heading) | Overview, Search |
| Risk | Vulnerabilities, Exposure, End of support, Reports |
| Inventory | Configuration items, Business services, Applications, Product models, Locations |
| People | Organizations, Teams, People |
| Data sources | Imports, Sources, Jobs, API log |
| Administration | Data model, Lists, Rights, Access, Settings |

New pages join an existing group; a new group needs at least three pages. Administration shows only to Cairn administrators.

### Organization scope

A multi select in the top bar: the person's organizations, "All my organizations" first, chosen names on the button ("Retail Banking, Insurance", then "3 organizations"). Shared IT infrastructure is always included, read only, marked by `c-org` with `lock`. Changing the scope reloads the page's data and is kept in the URL so links share the same view.

## Page header

Breadcrumb, then the title row: `h1` and its meta line on the left; actions on the right (secondary buttons, "More actions" menu, primary last). Tabs for in-page views sit at the bottom edge of the header. See Page header.

## Content widths

| Page type | Class | Max width | Notes |
| --- | --- | --- | --- |
| List | `c-page--list` | `content-list` 1920 px | Tables use the full width; the table scrolls inside the remaining height |
| Detail | `c-page--detail` | `content-detail` 1440 px | Two columns: main + `side-column` 320 px, `space-10` apart |
| Form | `c-page--form` | `content-form` 720 px | One column, left aligned, labels above fields |
| Text | `.c-prose` | `content-prose` 680 px | Descriptions, help, Markdown |

Pages are left aligned under the header, never centred in a wide screen. Page sides are `space-6` (24 px), `space-4` below 1024 px.

## Page templates

**List page.** Header (title, count in the meta line, Export, primary "Add item") → filter bar → table toolbar → table (sticky header, fills the remaining height) → pagination.

**Detail page.** Header (breadcrumb, name, class, organization, criticality, action pills, Print, More actions, Edit item) → tabs: Overview, Relationships, Impact, Software, Contacts, History. Overview uses the detail layout: description and attributes in the main column, owner, team, organization, criticality, location and last change in the side column.

**Form page.** Header (title, no actions) → `c-form` with sections → sticky action bar (Save, Cancel). Quick edits of 1 to 4 fields happen in a drawer instead.

**Overview (CISO and risk manager).** Header with Print and Export → number tiles (business services at risk, items matching a CVE, critical items without owner, items past end of support) → "Business services at risk" table ranked by criticality, then by number of matched CVEs → charts (stacked bar by criticality per organization, exposed items per week).

## Breakpoints

| Width | Behaviour |
| --- | --- |
| 1440 px and up | Everything as designed; tables show all default columns |
| 1024 to 1439 px | Same layout; tables scroll sideways inside their region when columns do not fit |
| below 1024 px | Navigation becomes an overlay (`menu` button); detail pages are one column with side facts first; page sides 16 px; dialogs and drawers take the full width minus 16 px |

## Room for longer text

French labels run about 30% longer. Buttons size to their label, tabs scroll sideways, the navigation is 248 px, labels sit above fields, fact lists give labels 36% of the width and wrap them, and page titles wrap instead of truncating.
