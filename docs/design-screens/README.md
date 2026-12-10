# Cairn screens

These are the screens drawn with Claude Design, on top of the
[design system](../design-system/README.md). They are the reference for the
UI overhaul. Nothing under `ui/` uses them yet.

- Source: the "Cairn screens" design canvas in Claude Design, copied on
  2026-12-09. The files here are the canvas files, unchanged.
- `canvas.json` lists the boards, their titles and their order.
- Each `*.dc.html` file is one board. It uses the `c-*`, `t-*` and `u-*`
  classes of the design system. Every class it uses exists in
  `../design-system/components/bundle.css` or `../design-system/tokens.css`.
- The boards load the design system styles and a viewer script from Claude
  Design. Opened from this folder, they show no styles. Open the canvas in
  Claude Design to see them.
- The canvas also had a copy of `tokens.json`. It is the same file as
  `../design-system/tokens.json`, so it is not copied again.

## Boards

Only group 2A of the screens prompt is drawn so far.

| Board | File | Status |
|---|---|---|
| Home, product owner who can edit | `Main.dc.html` | To come |
| Home, CISO, read only | `Home-ciso.dc.html` | To come |
| Home, loading, empty and error states | `Home-states.dc.html` | To come |
| Top bar menus: organization scope, notifications, user menu | `Topbar-menus.dc.html` | Scope and user menu: redesign. Notifications: to come (7.3) |
| Global search | `Search.dc.html` | To come (6.1) |
| View as of a date | `As-of.dc.html` | To come (6.5) |
| Page not found | `Not-found.dc.html` | Exists, redesign |
| Shell below 1024 px, navigation open | `Narrow.dc.html` | Exists, redesign |
| Sign-in states | `Signin-states.dc.html` | Exists, redesign |

## Screens not drawn yet

These groups of the screens prompt have no board yet:

- 2B Configuration items: CI list, CI detail, create and edit form, delete
  preview, bulk modify, deleted items, duplicates report, locations.
- 2C People and organizations: organizations, teams, people.
- 2D Security and software: software, CVE list, CVE page, exposure, feeds,
  licences.
- 2E Sources and imports: CSV import, sources, "which source wins" rules,
  sync runs, review queue.
- 2F Reports: advanced search, saved searches, audit, dashboards, end of
  support.
- 2G Administration: data model, lists, product models, rights, access by
  organization, jobs, API log, webhooks, notification settings.

## Notes for the overhaul

- **Navigation.** The boards use the groups Home, Inventory, Security,
  People, Reports, Sources and Administration. This follows the roadmap
  better than the groups in `../design-system/layout.md` (Risk, Inventory,
  People, Data sources, Administration), which name pages that are not
  planned (Business services, Applications, Settings). Use the groups of the
  boards; `layout.md` should be updated in Claude Design.
- **Home** is new: the roadmap has no start page. It uses counts and trends
  ("2 more than last week"), so it needs the dashboards (6.6), the state at
  a past date (6.5) and CVE matching (5.3) first. Until then, the start page
  stays the CI list. "Change this page" (a home that each person can change)
  is not in the roadmap.
- **Sign-in states** add an "Email the administrators" link and an error
  reference to give the service desk. Both need data that Cairn does not
  have yet: an administrators' address and an id for each sign-in error.
- **Page not found** shows "Error 404" in small muted text above the title.
  The UI guideline asks for no eyebrows above headings: drop that line.
- **Addresses.** The boards show item pages at `/items/<id>`. The app uses
  `/cis/<id>`. Keep the app's addresses unless we decide to change them.
- **Inline styles.** The boards use about 140 `style` attributes for one-off
  layout. When we build a screen, turn the repeated ones into classes.
