# Layout

Desktop first, designed for 1280 to 1920 px, fully usable at 1024 px, simplified below 1024 px for tablets.

## App shell

- **Side navigation** (`c-sidenav`, `sidenav-width` 248 px, `bg-app`): the mark and "Cairn" at the top, aligned with the top bar; groups below; nothing at the bottom but the link "Administration" (see below), the switch "All pages" (when the navigation follows a profile) and rare links (Help, About). The button "Navigation" (`panel-left`) in the top bar hides it until the page is reloaded.
- **Top bar** (`c-topbar`, `topbar-height` 48 px, sticky, keeps the class `top`): the button "Navigation", "Find an item" (suggestions in groups: items, vulnerabilities, people and teams, pages and actions the person may open; Ctrl+K or Cmd+K goes to it; Enter opens the chosen suggestion, or the one exact match, a CVE id opens its page, other words open the item list searched everywhere, `/?in=everywhere&q=<words>`), then on the right a toolbar (one stop of the Tab key, arrow keys inside): "Past date" (`calendar`, opens Search at the end of a day), "Display" (theme Light, Dark or System; row height; the "/" key), the person's name and roles, and "Sign out" as visible text. The organization scope (below) is the first button of that toolbar, for a person who reads more than one organization.
- **Page** (`c-main`): an optional banner, then `c-page` with the page header and content.

### Navigation groups

Group names are nouns people use; pages inside are sorted by how often they are used, not alphabetically. Group headings are buttons that open and close the group (`aria-expanded`); all groups are open by default, Cairn remembers a group the person closed, and the group holding the current page is always open. No counts or pills in the navigation, no icons on its items.

| Group | Pages (link names) | Routes |
| --- | --- | --- |
| (no heading) | To do, Configuration items, Search | `/todo`, `/` (also `/cis/*`, `/bulk/*`, `/deleted`), `/search` |
| Inventory | Locations, Software, Product models, Duplicates, Templates | `/locations`, `/software`, `/product-models`, `/duplicates`, `/templates` |
| Security | Vulnerabilities, Patches | `/vulnerabilities`, `/patches` |
| People | Organizations, Teams, People | `/organizations`, `/teams`, `/people` |
| Reports | Dashboards, Saved searches, Data quality, End of support | `/dashboards`, `/saved-searches`, `/quality`, `/end-of-support` |
| Sources | Sources, Sync runs, Records to review, Records to link, Identification rules, Which source wins, Feeds, Import | `/sources`, `/sync-runs`, `/sync-review`, `/records-to-link`, `/identification-rules`, `/recon-rules`, `/feeds`, `/import` |
| Administration | Data model, Lists, Uniqueness rules, Rights, Access, Jobs, API log | `/data-model`, `/lists`, `/uniqueness-rules`, `/rights`, `/access`, `/jobs`, `/api-log` |

"Import" shows only to people who may write items; "API log" only to people who may read it. A link that moves into the navigation leaves the page that had it, so a page never shows the same link twice. "Deleted items" stays a link of the item list (its tests find it there), so it is not in the navigation: the list is the current page there. The app shell keeps this list in one file, `ui/src/app/nav-items.ts`.

The table above is the full navigation: the profile "Everything" (sign-in off) and the switch "All pages". A person who signs in sees the links of their profile ([ADR 0064](../adr/0064-views-by-role.md)), in the same groups and order, except that a link may sit in another group for one profile (`groupFor` in `nav-items.ts`: Software is under Security, after Patches, for the Security profile, UX plan step U14). "Search" goes with "Configuration items" in every profile. The set-up pages (Feeds, Identification rules, Which source wins, the Administration group) are in no short navigation: they are in the Administration area (below). A person who signed in also has the link "Home" (`/home`) at the top of the navigation. The link of the page shown is always there. "To do" (UX plan step U15) stands for Records to review, Records to link and Duplicates: those links are in no short navigation, only in the full one (and on their own page).

| Profile (roles) | Links |
| --- | --- |
| Editor (`product-owner`, `operator`) | Configuration items, Search, Locations, Templates, Vulnerabilities, Patches, Organizations, Teams, People, Dashboards, Data quality, End of support, Import |
| Security (`rssi`, `risk-manager`) | Configuration items, Search, Software, Vulnerabilities, Patches, Organizations, Teams, People, Dashboards, Saved searches, End of support |
| Reader (`it-manager`) | Configuration items, Search, Locations, Vulnerabilities, Organizations, Teams, People, Dashboards, Saved searches, Data quality, End of support |
| Data care (`importer`) | To do, Configuration items, Search, Locations, Software, Product models, Templates, Organizations, Teams, People, Dashboards, Saved searches, Data quality, End of support, Sources, Sync runs, Import |
| Administrator (`admin`) | the links of Data care; the set-up pages are in the Administration area |

### Administration area

A second navigation for the set-up pages (UX plan step U3, `ui/src/app/admin-items.ts`). The link "Administration" (`chevron-right`) at the bottom of the work navigation, above the switch "All pages", opens its index page `/administration`; it is there for the profiles Administrator, Data care and "Everything", and with "All pages". The area navigation has the mark, "← Back to Cairn" (`chevron-left`, to the item list), the link of the index page, then the pages in groups. Its group names are plain labels, not buttons: the area is short. Following "Administration" or "Back to Cairn" swaps the navigation; the focus then goes to the current link of the other one (WCAG 2.4.3). The index page lists the same links in sections, each with one line on what the page is for.

| Group | Pages (link names) | Routes |
| --- | --- | --- |
| Data model | Data model, Lists, Uniqueness rules | `/data-model`, `/lists`, `/uniqueness-rules` |
| Sources | Sources, Identification rules, Which source wins, Feeds | `/sources`, `/identification-rules`, `/recon-rules`, `/feeds` |
| Quality | Data quality rules | `/quality` |
| Access | Access by organization, Rights by role, API log | `/access`, `/rights`, `/api-log` |
| System | Jobs | `/jobs` |

An administrator sees every part. Data care sees all but the Access group (and the API log is only for its readers). Every page keeps its address. The area navigation shows on the index page; on a set-up page when the work navigation of the person has no link for it (the short navigation of an administrator or of Data care); and on any page of the area reached from the area, until the person opens another page. Elsewhere the work navigation shows: with sign-in off and with "All pages" it is the full navigation of today, set-up pages included, so a set-up page opened by its address or from that navigation shows it, as before.

In the area, "Rights" is named "Rights by role" and "Access" "Access by organization" (the page titles do not change). The full work navigation keeps the old names "Rights" and "Access" for now: old end-to-end tests find these links by them. A page of the area that is also a daily page (Sources, Data quality) opens with the work navigation unless the person comes from the area.

Below 1024 px the navigation is an overlay: the same button "Navigation" (`menu`) opens it, and Escape, a click beside it, a link (the focus then goes to the page) or Tab out of it closes it.

New pages join an existing group; a new group needs at least three pages.

### Organization scope

A multi select in the top bar: the person's organizations, "All my organizations" first, chosen names on the button ("Retail Banking, Insurance", then "3 organizations"). Shared IT infrastructure is always included, read only, marked by `c-org` with `lock`. Changing the scope reloads the page's data and is kept in the URL so links share the same view.

As built (UX plan step U18, `ui/src/app/org-scope.ts`, `ui/src/app/ui/scope-panel.ts`):

- The button "Organizations" (`building-2`) shows "All organizations", the chosen names, or "3 organizations". It is drawn only for a person who reads more than one organization (`GET /me/organizations`, shared ones not counted); with sign-in off there is none. Below 1024 px it shows only its icon, with the size of the other icon buttons (`control-md`) and its name as a tooltip.
- The scope applies only while the button is drawn (or while the organizations of the person load, `OrgScope.applies`): with sign-in off, for a person of one organization, or when `GET /me/organizations` fails, a link with `?org=` narrows nothing and the address drops `org`.
- Its panel "Scope" (loaded on first use) is the MultiSelect part in its tick-box form (`ui/src/app/ui/multi-select.ts`): "All my organizations" first, then the organizations; the line "Shared IT is always shown:" with the names of the shared organizations; with `lock`; "Show 2 organizations" and "Cancel". Nothing changes before "Show". Below 640 px every panel of the top bar (Scope, Past date, Display) spans the window under the top bar (`position: fixed`, `space-2` from each side), so none starts off the screen at 320 px.
- The scope is kept in the address as `?org=<id>,<id>`. The router's serializer adds it to every internal address that has none (links, page changes, the address bar), so it stays from page to page and in links opened from a page.
- The API keeps the items of the chosen organizations, of the organizations under them, and always of the shared organizations (`scope` of the list operations, `party.organization_filter`).
- Pages that follow it: the item list (and its views and export), Vulnerabilities and the page of a CVE, Patches and the page of an advisory, Data quality and the page of a rule. Their own "Organization" filter follows the scope: it offers only the organizations of the scope, those under them and the shared ones ("All organizations shown"), and a new scope clears it. A filter of the address outside these choices stays in the list: "Retail (outside the organizations shown)" for an active organization (a link of Home opens one), "Another organization (inactive or unknown)" otherwise. The key `organization` stays the filter of a page (one organization, exactly). A page of one CVE or one advisory reads its items again when only the query changes (a new scope, Back to another organization); `tests/test_ui_org_scope.py` checks that each page that follows the scope follows `queryParamMap`, and that each call of a wrapper method with `scope` passes it.
- Pages that do not follow it yet: Home (its blocks), To do, Sync runs and Jobs (their APIs have no organization filter), Search, Dashboards, Saved searches, End of support, Locations, Software, Organizations, Teams and People (their `organization` is another question: the people of an organization).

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

**List page.** Header (title, count in the meta line, primary "Add item", "More") → view picker, when the list has views ("View: All items", the view in the address) → filter bar, rare filters folded → folded tools ("More filters", "Columns", "As of", "Export") → table toolbar → table (sticky header; tick boxes for people who may change items, then the bulk bar) → pagination. The item list (`ci-list.ts`) is the example.

**Detail page.** Header (back link, name, class, organization, criticality, action pills that show only what needs action, "More" with Delete last, Edit last) → tabs as addresses (on the item page: Overview, Relations, Security, Sources, Activity, All sections; `?tab=`) → the detail layout: the key facts in the side column (organization, location, criticality, end of support, lifecycle, created, last update; a pencil opens the quick edit of owner, support team, criticality and lifecycle in a drawer), and the sections of the tab in the main column. The tab "All sections" shows every section at once, with the section navigation ("Sections"); print and open mode use it.

**Form page.** Header (title, no actions) → `c-form` with sections → sticky action bar (Save, Cancel). Quick edits of 1 to 4 fields happen in a drawer instead.

**Home.** A short stack of blocks chosen by the profile (`home-blocks.ts`), each one question with its own request, error and link to the full page. Security (CISO and risk manager): the line of the feeds, number tiles with the counts of the Vulnerabilities page, "Business services at risk", "Open exposures over time", Print. Editor: "Needs your action", "Recent changes to your items". Data care and Administrator: the "To do" counts, the runs and sources that need them, and "Platform" for an administrator. Then "My items", "Starred searches", "Starred dashboards".

## Breakpoints

| Width | Behaviour |
| --- | --- |
| 1440 px and up | Everything as designed; tables show all default columns |
| 1024 to 1439 px | Same layout; tables scroll sideways inside their region when columns do not fit |
| below 1024 px | Navigation becomes an overlay (`menu` button); detail pages are one column with side facts first; page sides 16 px; dialogs and drawers take the full width minus 16 px |

## Room for longer text

French labels run about 30% longer. Buttons size to their label, tabs scroll sideways, the navigation is 248 px, labels sit above fields, fact lists give labels 36% of the width and wrap them, and page titles wrap instead of truncating.
