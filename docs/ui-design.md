# UI design guideline

This is the design guideline for every Cairn screen. Read it before you
change anything under `ui/`.

Source: [LLM UI Smells & How to Avoid Them](https://gist.github.com/birep/bb865b2799d3f86d55fde62d7911afbb)
(gist by birep, revision `3a763f1`, copied on 2026-12-08). The text below the
line is a copy of that gist, with only Markdown format fixes for our linter.
Do not change its words here. To change a rule for Cairn, add it to
"Cairn rules" below.

## Cairn rules

- Cairn is an internal tool for operations and security people. Screens are
  for work: tables, facts, links. Plain is the goal, not a problem.
- Run the checklist in section 4 on every UI pull request, and say in the PR
  that you did.
- The design system in [design-system/](design-system/README.md) is the
  base of every screen: tokens, layout, components and copy
  ([ADR 0061](adr/0061-ui-overhaul-design-system-adopted.md)). System fonts
  only. A new colour needs a reason (a state the user must see).
- Colours, sizes, spacing and fonts come from the tokens
  (`ui/src/tokens.css`, built from `docs/design-system/tokens.json` by
  `docs/design-system/handoff/build-tokens-css.py`; never edit it by hand).
  No literal colour in `ui/src/app/ui/`: use `var(--…)`.
- The dark theme is only `data-theme="dark"` on `<html>`. The shell
  (`app.ts`) sets the attribute from the theme of the Display menu: Light
  (the default), Dark, or System, which follows the operating system
  (matchMedia); `tokens.css` has no `prefers-color-scheme` copy. A printed
  page is always light. Every page was checked in dark (step 9 of the UI
  rework), so `index.html` no longer forces light. A new page must read
  well in both themes: colours only from tokens, no literal colour
  anywhere in `ui/src/app/` (`tests/test_ui_design_system_final.py`).
- The old variable names (`--ink`, `--muted`, `--line`, `--link`,
  `--error`, `--soft`) are not used any more: use the tokens
  (`--text`, `--text-muted`, `--border`, `--text-link`, `--error-text`,
  `--bg-sunken`). `styles.css` still defines them only because an older
  test asks for them.
- Class names: blocks `c-<block>`, parts `c-<block>__<part>`, variants
  `c-<block>--<variant>`, utilities `u-*`. States are native attributes or
  ARIA (`disabled`, `aria-current`, `aria-expanded`…), not classes.
- Shared components live in `ui/src/app/ui/`: standalone, one file each,
  with a style of at most 4 kB. No barrel `index.ts`.
- One primary button per view. A destructive button is never primary.
- Icons: Lucide (ISC licence, notice in `ui/public/third-party-licences.txt`),
  one file per icon in `ui/src/app/ui/icons/`, drawn by
  `ui/src/app/ui/icon.ts`. Never one map of all icons: it would put every
  icon in the first download. No icons on navigation items, headings or
  column headers. An icon never replaces a word, except in the icon
  buttons the design system lists (they have an `aria-label`).
- The shell writes nothing to the browser storage by itself. Only a choice
  the person makes (theme, row height, the "/" key, a closed navigation
  group, "All pages") is kept, by `ui/src/app/ui/prefs.ts`, and only when
  they change it.
- The top bar has, from left to right: "Navigation", "Find an item", then
  a toolbar with "Past date" (a calendar icon), "Display", the person's
  name and roles, and "Sign out". The toolbar is one stop of the Tab key
  (it reaches "Sign out" first); Left, Right, Home and End move between its
  buttons. "Find an item" suggests, in groups (UX plan step U8,
  `ui/combobox.ts`, a combobox with a grouped listbox named "Suggestions",
  loaded on the first click or key in the field): Items (by name),
  Vulnerabilities (a CVE id, or its start), People and teams, Pages and
  Actions (`ui/src/app/find-pages.ts`). Pages and actions follow the
  rights of the person (the check of the route): every page they may
  open, those of their profile first, so a rare page stays one step
  away. A polite live region, without `role="status"`, says the count of
  each kind found. Enter opens the chosen suggestion; with none chosen,
  the one suggestion whose name is the words typed; a CVE id always
  opens the CVE page; other words open the item list searched
  everywhere. "Past date" opens Search at the end of the chosen day.
  "Display" holds the theme, the row height of tables and the "/" key.
  Ctrl+K (Cmd+K) puts the focus on "Find an item" from anywhere (a key
  with a modifier, so WCAG 2.1.4 allows it), but on a Mac Ctrl+K in a
  text field stays with the field (it deletes to the end of the line
  there). The "/" key does the same
  only when the person turns it on in "Display" (off by default, WCAG
  2.1.4): a key of one character must not move the focus by surprise.
- Views by role ([ADR 0064](adr/0064-views-by-role.md)): the UI takes a
  profile from the roles of the person (`ui/src/app/profile.ts`; both
  `product-owner` and `operator` give Editor,
  [ADR 0066](adr/0066-operator-role-and-product-owners-on-the-application-side.md)).
  Every role of the API has a profile (`tests/test_roles_everywhere.py`). A profile
  only sets defaults, such as the links of the navigation. It gives no
  right and removes no right: the API decides. With sign-in off the profile
  is "Everything" (all links, as before). A person with several roles gets
  the links of each. Every navigation link says which profiles see it; the
  switch "All pages" shows all links, and the link of the page shown is
  always there. Set-up pages live in the Administration area, a second
  navigation opened from the link "Administration" at the bottom of the
  work navigation (`ui/src/app/admin-items.ts`,
  `docs/design-system/layout.md`).
- Home (`/home`, UX plan step U5): a person with a role who signs in on
  the start page lands there; with sign-in off the item list stays the
  start page. A person who signed in has the link "Home" at the top of
  the work navigation. Home is a short stack of blocks chosen by the
  profile (`ui/src/app/home-blocks.ts`); the person adds to it by
  starring dashboards and saved searches, and there is no page editor.
  Each block is one question, its own request in a `@defer` block, its
  own error, and one link to the full page; an empty block says the next
  step (`div[appEmpty]`, one action). Only the block "My items" asks
  `GET /me/person` (the person of the sign-in); `GET /me` reads no
  database, so the sign-in never waits on it.
- Home for the Security profile (UX plan step U6,
  `ui/src/app/home-security.ts`): the line of the feeds under the header
  (a warning Banner that names the feed when one is late or its last
  import failed), the counts of the Vulnerabilities page as number tiles
  (each a link to that page with the filter that gives the same number),
  "Business services at risk", "Open exposures over time", and "Print".
  Existing APIs only; the services come from the pages of the most urgent
  vulnerabilities that reach a business service.
- Home for the Editor profile (UX plan step U7,
  `ui/src/app/home-editor.ts`): "Needs your action" (number tiles of the
  person's items, then a table of the items that need an action, with
  why, criticality and since; from `GET /home/attention`) and "Recent
  changes to your items" (a table; each item links to its page, whose
  history has the values; from `GET /home/changes`), before "My items". A tile links to the search
  only when the search gives the same number.
- Home for Data care and an administrator (UX plan step U15,
  `ui/src/app/todo.ts`): the "To do" counts as a row of number links (from
  `GET /home/todo`, each the number of the page it opens), "Runs that need
  you" and "Sources with no recent successful run"; an administrator then
  gets "Platform" (`home-platform.ts`). The page "To do" (`/todo`) lists the
  same counts, one row per kind, each a link to the page of today: nothing
  is decided there. A count links to a page only when that page gives the
  same number (`todo-rows.ts`). Sync runs opens on "Needs action" for them
  (`?state=needs_action`, "Show all runs" one click away), and a run page
  starts with one sentence (`runSummary` of `run-text.ts`).
- The Administration pages (UX plan step U17): Access by organization opens
  on the task "Give access" (who, organization, level, each level with one
  line), then the grants and their history, then "Set-up" with the two
  switches and their state. Rights by role folds the classes to the top
  level; a cell that keeps the right of the class above is quiet. The data
  model is in five tabs (`?tab=`, `MODEL_TABS` of `data-model-logic.ts`);
  an old fragment link opens its tab. Jobs opens on "Failed or late" for an
  administrator and Data care (`?state=attention`, "Show all jobs" one click
  away): a link to `/jobs` names its state (a test checks it). The Activity
  tab of an item links to its API log (`/api-log?ci=`) for those who may
  read the log. "Platform" on the Home names the switches of access that
  are off.
- Names in the shell (side navigation, top bar) avoid the words that pages
  use for their own fields and buttons, so a test or a screen reader never
  finds two of them. No shell label or `aria-label` contains: Name, Class,
  Reason, Search, Show, State, Organization, Source, Kind, Result, File,
  Feed, Role, Who, Email, Language, Criticality, Package, Portal, Find by
  name. No shell button contains: Search (exact), Show, Save, Create,
  Delete, Add, Cancel, Print, Export, Remove, Restore, Import, Activate,
  or ends with "now". No shell link contains Jobs, Rights, Edit, Next or
  Previous, other than the navigation links. The shell adds no form,
  table, img, select, section with an h2, `role="status"` or
  `role="alert"` that stays on the page.
- A list page has, in this order: the page header (`ui/page-header.ts`),
  the filters, the table toolbar with the count and the row height
  (`ui/table-toolbar.ts`), the table in its scroll region (`ui/table.ts`)
  and the pages (`ui/pagination.ts`). The rows scroll with the page and
  the header row stays in view under the top bar: no scroll region inside
  the page, unless the table is wider than it. The item list (`ci-list.ts`) is the example. The shared
  components sit on the native element of the page (`table[appTable]`,
  `dl[appFacts]`), so the page keeps its roles, names and classes.
- A finished action keeps its inline `role="status"` message. Toasts are
  only for new flows (`ui/toast.ts`: a polite live region without
  `role="status"`).
- A question that stops the page (delete, remove, deactivate, a change
  of access) opens in a dialog: `dialog[appDialog]` (`ui/dialog.ts`) on
  the native `<dialog>`, around the page's own `form.confirm` with its
  title, fields and buttons. The page keeps the dialog in an `@if` and
  takes it away on `cancelled` (Escape) as on Cancel; an error of the
  action shows in the dialog. The focus goes in, stays in, and goes back
  to the button that opened it: give that button an `id` when the page
  hides it while the dialog is open. A click on the backdrop does
  nothing. No dialog on top of a dialog, and no Angular CDK. A side task
  that keeps the page in view (where a value comes from) opens in a side
  panel, `dialog[appDrawer]` (`ui/drawer.ts`), loaded with `@defer`.
- "More actions" (`app-menu`, `ui/menu.ts`) only when a page has more
  than two secondary actions; the primary action and the actions people
  use most stay visible.
- A list page with views (the item list, `ci-list.ts`, UX plan step U9)
  has a view picker ("View: All items", `app-menu` of links) above the
  filters. The view is in the address (`?view=`), and the filters narrow
  it. A bare address opens the default view of the profile
  (`items-view.ts`); an address with a key of the list opens as before.
  A rare choice of the filters is folded in a `<details>` whose summary
  shows "(1)" when it holds a choice, and it is open then. The saved
  searches are views of the picker; the starred searches and dashboards
  are on Home, not on the list (UX plan step U19).
- On the item list (UX plan step U10), a person who may change or delete
  items gets a tick box before each name (and one in the "Name" header
  for the page). Once one is ticked, a bulk bar (`items-bulk.ts`) says
  how many and opens the 3-step pages "Change items" and "Delete items"
  with them (`openBulk` of `bulk-target.ts`, as the search page does);
  its "Export" downloads the ticked items (a test on the field `id`).
  A reader sees no tick box. A quiet "Peek" after the name (shown on
  hover and focus) opens the summary of the item in a Drawer
  (`items-peek.ts`); the list stays. The tools of the search page are
  folded on the list toolbar: "More filters" (the condition builder),
  "Columns", "As of" and "Export". They are the same parts on both pages
  (`search-columns.ts`, `search-export.ts`, `as-of-banner.ts`): reuse
  them, do not copy their markup. Their choices are in the address
  (`?query=`, the format of `/search?query=`); the list then runs on the
  filter engine.
- The item page opens on a summary. Tabs give the depth. The tab "All
  sections" shows everything on one page (owner's answer to question 1 of
  the UX plan). The tabs are Overview, Relations, Security, Sources,
  Activity and All sections (`ci-tabs.ts` says which tab holds which
  section). A tab is an address (`?tab=security`, `nav[appTabs]` of
  `ui/tabs.ts`), so links and the back button work, and an old link to a
  section (`#contacts`) opens the tab that holds it. A tab shows a count
  only when it calls for action or helps to decide, never 0. Print and
  open mode (sign-in off) use "All sections". The header has one primary
  action (Edit) and the others in "More" (`ui/menu.ts`), Delete last; the
  action pills under it show only what needs action.
- A form that adds something to a page (a contact, a relationship) is
  closed until asked: `app-open-form` (`ui/open-form.ts`) shows a button
  with the words of the form title, opens the form in place with the
  focus on its first field, and `close()` after Save or Cancel gives the
  focus back to the button (UX plan step U12). One to four fields a person
  changes often (owner, support team, criticality, lifecycle on the item
  page) have a quick edit: a pencil button after the fact
  (`c-facts__action`) opens the one field with the reason fields in a
  Drawer (`ci-quick-edit.ts`); the full form stays behind "Edit".
  "Where does the value come from" (`c-facts__origin`) is only on a field
  that a source feeds.
- The Vulnerabilities page is a triage list (UX plan step U14,
  `vuln-filters.ts`): four quick filters as plain check boxes, the other
  filters folded in "More filters" (a `<details>`, open when it holds a
  choice), every filter in the address. The security pages
  (Vulnerabilities, a CVE, Patches) show the line of the feeds in their
  page header (`feed-line.ts`); it becomes a warning banner only when a
  feed is late or in error. A part of a page that is folded opens on
  paper.
- The organization scope of the top bar (UX plan step U18,
  `org-scope.ts`, `docs/design-system/layout.md`) is in the address
  (`?org=`) and kept on every internal link. A page that follows it reads
  its data again when only the query changes, and passes `scope` to each
  call (`tests/test_ui_org_scope.py`).
- The impact of an item is a list first (UX plan step U13,
  `ci-impact.ts`): two questions in the words of the person ("What breaks
  if this stops?", "What does this need?") as links that keep the view in
  the address, one table by class with the business services first, and a
  sentence with the numbers. A graph is drawn only behind a button ("Show
  the graph"): it is good for 20 items and poor for 200. A file the page
  builds from what it shows (the owners of the impacted items) is a CSV
  saved with `saveFile`, its cells safe from spreadsheet formulas.
- A chart is plain SVG in `div[appChart]` (`ui/chart.ts`): bars and lines
  in the data tokens (`--data-1`, a second series `--data-2` and dashed),
  grid lines in `--data-grid`, words in `c-chart__label` and
  `c-chart__tick`. The SVG is hidden from screen readers and its numbers
  are in a table too. A big number keeps the class `number` and takes
  `c-tile__value`. No pie, no colour per bar. The dashboards
  (`dashboard-charts.ts`) are the example.
- A page that shows the data of a past date says so in a banner
  (`div[appBanner]`, `ui/banner.ts`) under the page header, with one action
  to go back to today.
- A detail page has: the page header (name alone in the `h1`, a meta line,
  the actions, the primary one last), the section navigation
  (`ui/section-nav.ts`; on the item page, in the tab "All sections"), then
  the two columns of `ui/detail-layout.ts`:
  the side column with the key facts first in the page, the main column
  with one `section[appSection]` (`ui/section.ts`) per `h2`. The item page
  (`ci-detail.ts`) is the example. A printed page has the line of
  `ui/print-line.ts` on top.
- A form page has: the back link, the page header (title, no actions), then
  `form[appForm]` (`ui/form.ts`, one column of at most 720 px): the class
  first, then sections (`c-form__section`) and "About this change"
  (`app-change-fields` with `section`), and last the sticky action bar
  (`ui/form-actions.ts`: the primary button first, then Cancel). Each field
  is a `div[appField]` (`ui/field.ts`): the label above the native control,
  the hint and the error below it, `aria-invalid` and `aria-describedby` on
  the control. The words of a label never change, and a page has no second
  label with the same word. The item form (`ci-form.ts`) is the example.
- A tree page (organizations, locations) has the page header, "Expand
  all" and "Collapse all" in `div.c-tree__tools`, then `ul[appTree]`
  (`ui/tree.ts`) with `role="tree"` and its name. Each `li role="treeitem"`
  holds a `div.c-tree__row` indented by `--level`, the toggle
  (`span[appTreeToggle]`, a chevron hidden from screen readers), the link
  and a quiet `c-tree__meta`. One item is in the tab order; the arrow keys
  move and open or close a branch. The organizations page
  (`organizations.ts`) is the example.
- A task over several screens (the two imports, bulk delete, bulk change)
  shows its steps as a numbered line, `ol[appSteps]` (`ui/steps.ts`): the current step has
  `aria-current="step"`, the steps before it are done. It is not a
  navigation: it has no link, and the buttons keep their words.
- "Add a source" is a guided path over the pages of before (UX plan step
  U16, `source-steps.ts`): Source (the source form), Mapping (the mapping
  page with `?guide=1`), Test run and Schedule (`source-guide.ts`). Each
  step shows the Steps line and ends with "Next: " and the name of the next step. The source form
  has a basic part, then folded groups (`<details>`): "Safety stop",
  "Missing records", "Roles of its runs". Each summary shows the defaults
  and one line of help; a group is open when it holds a value that is not
  the default, or an error.
- "Import" is one entry (navigation and "More" of the item list,
  `import-start.ts`): its first step asks what the file is, then opens one
  of the two imports at their addresses of before (`/import`,
  `/import/file`).
- A set-up page that most teams never change (Identification rules, Which
  source wins) starts with `div[appPageIntro]` (`ui/page-intro.ts`): what
  it decides, an example, and "Most teams never change this."
- A file that people uploaded (the files of an item, `ci-attachments.ts`,
  ADR 0068) is downloaded through the generated client, with the bearer
  token, and saved with `saveFile`: never a plain link to the API, and
  never shown in the page. A file over the limit is refused before it is
  sent, and the drop zone always has the native file field as the
  keyboard path.
- A ticket of an outside tool (`ci-tickets.ts`, ADR 0069) is a link
  whose address comes from the server, also for the ticket of a change in
  the history (`GET /ticket-links`). The page never runs the pattern of a
  tool (a regular expression of PostgreSQL).
  Both are drawn only as http or https links (`safeHref`), with
  `rel="noreferrer"`. The labels of its fields avoid the word "Ticket" of
  "About this change": Tool, Reference.
- The page "Events" (`events-page.ts`, ADR 0070, Administration area,
  group System) is a list page like the API log: one filter (Type), the
  pages "Newer" and "Older" (one row more than the page, no count), and
  `?ci=` for the events of one item. An item that moved out is shown by
  its old name, without a link: it is in another organization now.
- The page "Webhooks" (`webhooks-page.ts`, ADR 0071, Administration area,
  group System, administrators) shows the host of each address only, never
  its path (it may hold a token); the full address is only in the field of
  the form "Change". The form "Add a webhook" (in `<app-open-form>`) also
  makes its trigger: the event types (checkboxes) and the organization.
  "Send a test" queues a call that the worker sends within about a minute,
  so the page says so instead of waiting. The short error codes of a
  delivery are shown in words. An address that does not parse is shown as
  "(invalid address)", never whole. The design of phase 7 names the entry
  file `notify-pages.ts`; we keep one file per page instead
  (`webhooks-page.ts` now, the page of triggers in step 6), like
  `events-page.ts`.
- The page "Triggers" (`triggers-page.ts`, ADR 0072, Administration area,
  group System, administrators) uses the condition builder of the search
  screen (`<app-condition-builder>`, with `FilterData` provided by the
  page), never a copy of it. Its messages of the engine go on the
  conditions, as in the editor of a data quality rule. The state of a
  trigger is "On", "Off" or "Needs a fix:" with the reason. The form "Add a webhook"
  keeps its simple first trigger (types and organization), and the page
  "Webhooks" links to "Triggers" for origins, a class and conditions.
  Since step 7 its form also chooses what a trigger does: "Call a webhook"
  or "Notify people in Cairn" (contact roles, people and teams, with
  `<app-contact-picker>`), and the states of a lifecycle change.
- The bell of the top bar (`bell-button.ts`, ADR 0073) shows the count of
  unread notifications of the person signed in, and nothing when there is
  no person for the sign-in. The top bar loads it in `@defer (on idle)`; its
  panel (`notifications-panel.ts`) and the page "Notifications"
  (`notifications.ts`, `/notifications`, not in the navigation: reached from
  the panel) load on first use. The count is asked every minute while the
  tab is visible (`every()` of `ui/later.ts`). Sentences are built in
  `notification-text.ts` from names and codes.
- The page "Notification settings" (`notification-settings.ts`,
  `/notification-settings`, ADR 0074, lazy) holds the email settings of
  the person signed in, and says "Email is not set up" when the deployer
  set no mail server. For an administrator it also shows the channels
  (the mail server, the hosts of webhooks, the address of the links) and
  "Send me a test email". It is in the Administration area (System) and
  in the navigation of an administrator; every person reaches it from the
  bell panel ("Settings") and the page "Notifications".
- The page "Alerts before a date" (`date-alerts-page.ts`, `/date-alerts`,
  ADR 0076, lazy, Administration area) lists the alerts and lets an
  administrator add, change, turn on or off, remove and count tonight's
  items ("Count tonight's items" runs the preview, which writes nothing).
  It does not edit the condition of an alert. The line of an alert in the
  bell says which date comes and in how many days; many items are one line.
- Mentions in notes (ADR 0075): typing `@` in the text of a note opens
  the person picker under the field (`mention-picker.ts`, loaded with the
  notes): the people search, Down and Up with the focus kept in the field
  (`aria-activedescendant`), Enter or Tab inserts `@username` and a space, Escape
  closes the list only, a polite live region says the count. A mention the
  server resolved is a router link to the person (`mentions.ts` cuts the
  text, `app-markdown` binds it as text); any other `@name` stays text.
  The line of a mention says "ana mentioned you in a note on alpha-app",
  and the name of the item links to the note (`?tab=activity#note-<id>`).
  The notes read older pages until that note is shown (at most 1,000, else
  a short message), then it comes into view and takes the focus (the item
  has `tabindex="-1"`); a link followed on the page does the same.
- The styles of a component reach its own host element with `:host`, never
  with its host class: `.c-x .c-table` in a component with
  `host: { class: 'c-x' }` matches nothing (checked by
  `tests/test_ui_host_class_styles.py`).
- Status pills and badges only for states that need action (for example a
  CI that failed to reconcile, or a CVE match). Never for normal states.
- End of support of an item is plain text ("Supported", "Ends soon",
  "Ended", "Not known"), with the date. Only "Ended" uses the error colour:
  the end of support has passed and someone must act. "Ends soon" is a
  normal state, not a warning badge.
- No emoji in the UI.
- Copy names the user's task and data. It does not describe our stack,
  our API or how the data is stored.
- Pages load on first use ([ADR 0023](adr/0023-ui-pages-load-on-first-use.md)).
  A new page is a route with `loadComponent` in `ui/src/app/app.routes.ts`,
  not `component`. Only the item list, the item page and the sign-in pages
  are in the first download. Put guards, menu checks and helpers that other
  code needs in a small file, never in the page file. Pages of one area
  share one entry file (like `party-pages.ts`). Keep the first download
  under 500 kB (`npm run build` shows "Initial total"; the owner raised the
  aim from 450 kB on 2026-12-12 for the UI rework), and
  `ui/src/styles.css` under 24 kB. Parts of the shell that are not needed
  at once (the suggestions, the panels of the top bar) load in `@defer`
  blocks. While a page
  downloads, the shell (`app.ts`) hides the page being left and shows
  "Loading the page…", so no click or typing goes to a page that is closing.
- Keep the first download small. The build does not split a file between
  chunks: as soon as one page of the first download uses a file, every part
  of it that any page uses goes into the first download. So:
  - Each generated API function has its own file
    (`ui/src/app/api/sdk/<name>.gen.ts`, see `ui/openapi-ts.config.ts`).
    Import it from that file, never from `./api`: `./api` only gives the
    types. A function then costs bytes only in the chunks that use it.
  - Put the calls of pages loaded on first use in a service of that area
    (like `AccessApi`, `PartyApi`, `CatalogApi`), not in `ApiService`.
    `ApiService` keeps the calls of the first pages and the writes that
    `tests/test_ui_checks.py` keeps there.
  - On the item page, the panels below the relationships (contacts,
    sources, software and the others) and the panels that only some items
    or some users need (racks, subnets, groups, "Link to another item")
    are `@defer (on immediate)` blocks, so each is its own chunk. Such a
    panel shows a moment after the rest of the page.
  - On the item list, the parts around the table (its views, "More",
    the folded tools, the bulk bar, "Peek") are `@defer` blocks too; the
    tools, the bulk bar and "Peek" share one block (`items-tools.ts`).
    An edit dialog that opens on a click (the attributes of a
    relationship) is a `@defer` block inside its `@if`.

## Left for later

Open points of the UX plan (steps U1 to U19) that are not built yet:

- The Security profile opens the item list on "All items". The plan's
  default view "Items with an open vulnerability" is not built.
- The page of a CVE has no folded "Open exposures over time" (the trend of
  one CVE). The trend is on Home for Security and on the Vulnerabilities
  page only.
- The list of decisions on the page of a CVE (and of an item) is not
  narrowed by the organization scope of the top bar; nor are Home, To do,
  Sync runs, Jobs, Search, Dashboards and the pages of Inventory and
  People.
- "Last week" comparisons of the Home tiles: they need counts at a past
  date.
- The full work navigation keeps the names "Rights" and "Access" (the
  Administration area says "Rights by role" and "Access by organization");
  "Configuration items" keeps its name. Decide again with French (7.5).
- The screens of phase 7 (notes, files, tickets, notifications) go in the
  tab Activity of the item page, Administration and Home, as the plan
  says.

---

<!-- pyml disable md036 -->
## LLM UI Smells & How to Avoid Them

> *"The worst thing you can have in cinema is an unmotivated camera move. If you're panning across a scene, you better be following something moving through it, and that thing must have importance to the story. Otherwise, it's just 'Look at me, I'm a director' bullshit. A dolly-zoom that doesn't convey vertigo is just a director showing off a trick."*

The exact same sickness has infected AI-generated software. LLMs constantly inject the digital equivalent of unmotivated camera moves: scroll parallax for the sake of parallax, ambient glowing purple orbs, glassmorphism blur filters, and gratuitous metadata eyebrows.

This guide outlines why models generate UI slop, catalogues the loudest smells, and provides practical rules for building restrained, human-grade interfaces.

---

### 1. The Core Philosophy: The Motivated Move

In filmmaking, camera placement, lighting, and movement exist solely to serve the narrative and orient the audience. In UI/UX design, visual flourish and layout exist solely to **orient the user, communicate state, and reduce cognitive friction**.

- **Slop:** Adding an animated gradient border, a glowing backdrop blur, a pulsing green dot, and a monospace eyebrow because "it looks like modern software."
- **Craft:** Asking, *"Does this flourish communicate a state change or guide attention to a high-priority action?"* If the answer is no, it is unmotivated. Cut it.

If an element does not help a user understand what the tool does, where they are, or what action to take next, it is visual noise.

---

### 2. Why LLMs Emit Slop

Understanding the root cause helps you diagnose and prevent it:

1. **Distributional Convergence (The "Statistical Mean"):**  
   LLMs generate the most probable next token. Unconstrained, an LLM's visual choices converge on the statistical average of every generic Tailwind/Dribbble/tutorial page scraped between 2019 and 2024: purple gradients, rounded cards, Inter font, 3-column feature grids.
2. **The RLHF "Flamboyance" Trap:**  
   Models are tuned using human feedback. Evaluators rating responses quickly tend to reward output that *looks* high-effort, flashy, and complete at a glance. Flashy marketing fluff, decorative badges, and whiz-bang styling score higher with hasty reviewers than quiet, functional restraint.
3. **Context Leakage (The Agent "Thinking Out Loud" on the Canvas):**  
   When an LLM is prompted with implementation details, instructions, or goals, it frequently bleeds that internal prompt context into user-facing copy and decorative headers. A developer says *"Make this run client-side in the browser"*, and the LLM plasters *"100% Client-Side WebAssembly Processing"* across the header.

---

### 3. The Taxonomy of UI Smells

#### Smell 1: Monospace "Eyebrows" & Tactical Furniture

- **The Smell:** A tiny, uppercase, tracking-spaced, monospace label stamped above every single header or card:
  `01 — FUNCTION, NOT FORM // ACTIVE | 37 UNITS` or `// SYSTEM STATUS: OPTIMAL`.
- **Why it happens:** The model tries to make a generic container look "technical", "structured", or "futuristic." It's decorative cargo-culting.
- **The Fix:** Remove the eyebrow. If the header alone (`Project Settings`) communicates what the section is, you don't need `// 02 — CONFIGURATION MODULE`.

#### Smell 2: Context Leakage in Copy & Headers

- **The Smell:** The UI constantly explains its own backend, architecture, or prompt parameters to the end user:
  - *"Built with Hugo. Written from Neovim."*
  - *"All files processed locally in your browser for privacy."* (on an internal utility)
  - *"One campus. One app."* (leaking the executive client brief)
  - *"Real services, no mocks."* (in code or test descriptions)
  - *"Your upload is in the queue."* / *"Not processed yet."* (the server's state, not the person's)
  - `[Save 3 contacts as known people]` (a database field, `relation: known`, turned into a label)
- **Why it happens:** The model cannot separate *instructions given to it* from *what the user needs to read*.
- **The Fix:** Audit every string through the user's eyes. Does the person using this tool care about your build tool or architectural constraints? If not, delete it.

#### Smell 3: Pulsing Badges & Fake Telemetry

- **The Smell:** Pulsing neon green or blue radar dots beside labels that have no reason to pulse:
  - An `ACTIVE` badge on a student ID profile that is *always* active while logged in.
  - A `VERIFIED` pill next to an internal system logo.
  - `LIVE`, `SYNCED`, or `SYSTEM READY` badges on static pages.
- **Why it happens:** The LLM's training data is packed with SaaS landing pages showcasing simulated dashboards.
- **The Fix:** Badges are for **exceptional state changes** (e.g., `DISCONNECTED`, `ERROR`, `SYNCING (3 items left)`). If a state is normal and perpetual, do not display a badge. Never animate a badge unless it represents an in-flight background process.

#### Smell 4: The Generic Purple / Aurora Monoculture

- **The Smell:** An unprovoked `#6366f1` / `#8b5cf6` indigo/violet primary button, 135° diagonal gradients, and giant blurry gradient "aurora" blobs in the background.
- **Why it happens:** It is the single most over-represented color scheme in modern template libraries.
- **The Fix:** Ground your palette. Use high-contrast neutrals with a single, deliberate, brand-specific accent color. Never use a gradient where a flat, confident solid color works better.

#### Smell 5: "Fingernail" Cards & Card Inception

- **The Smell:** Cards featuring a curved notch or colored pill tab sticking out of the top edge ("fingernails"), or nesting cards inside cards inside cards inside a `repeat(auto-fit, minmax(280px, 1fr))` grid.
- **Why it happens:** LLMs struggle with whitespace and visual hierarchy. Rather than using typographic scale or margins to separate content, they wrap everything in a bordered container (`border border-slate-200 rounded-xl p-4 shadow-sm`).
- **The Fix:** Separate content with spacing, divider rules, or subtle typographic hierarchy. Establish priority: make the primary workspace large and asymmetric; make secondary details compact.

#### Smell 6: Emoji & Icon Over-Decoration

- **The Smell:** Every header, navigation link, and bullet point has an emoji prefix:
  - `🚀 Fast Performance`
  - `✨ Smart Workflows`
  - `💡 Pro Tip`
- **Why it happens:** LLMs reach for emojis as a zero-dependency shorthand for iconography.
- **The Fix:** Ban emojis in UI controls and headings entirely. If an action or navigation item needs an icon, use a consistent, single-weight icon set (e.g., Lucide, Phosphor, Heroicons) and ensure the icon adds clarity, not just color.

#### Smell 7: Performative Marketing Copy ("Study-Group Slop")

- **The Smell:** Every screen reads like an insecure startup landing page:
  - Verbs: *Elevate, Supercharge, Unleash, Streamline, Empower, Unlock, Transform.*
  - Taglines: *"Experience the power of task management with our cutting-edge intuitive interface."*
  - Empty syntactical formulas: *"It's not just a dashboard — it's your command center."*
  - Login screens with seven slogans: *"YOUR LANGUAGE SPACE — Thoughtful practice. Your pace. Your progress. Sign in to pick up where you left off."*
  - A hint beside a button that repeats the button: `[Add a reference]` *"Add a reference to something whose value you know, then type its value."*
  - A disabled button labelled with an instruction: `[Select items to import]`
- **Why it happens:** RLHF annotators reward enthusiastic, polished-sounding prose. When an LLM doesn't know what a screen does, it fills the void with vacuous corporate optimism.
- **The Fix:** Write literal, humble, human copy:
  - Bad: *"Supercharge your team's velocity with next-generation issue tracking."*
  - Good: *"Assign bugs, track progress, and ship updates."*
  - Bad: *"Welcome back, Alex! ✨ Ready to unleash today's potential?"*
  - Good: *"Projects"* or *"Open Tasks"*.
  - Bad: `[Add a reference]` with a sentence explaining it.
  - Good: `[Add a known value]` and no sentence.

#### Smell 8: The Second-Order "Tasteful AI" Trap

- **The Smell:** In an attempt to avoid generic Tailwind purple, the LLM over-corrects to a predictable "indie-hacker aesthetic":
  - Background: Warm oatmeal / cream paper (`#FBF9F5`)
  - Typography: High-contrast editorial serif (Fraunces, Playfair, Cormorant) paired with JetBrains Mono
  - Accents: Terracotta, clay, or sage green
  - Decorative double slashes (`//`) on tech headings
- **Why it happens:** The counter-trend to slop has itself become a statistical average.
- **The Fix:** Match the design language to the actual medium and problem domain. An enterprise inventory tracker shouldn't look like a 19th-century apothecary catalogue.

---

### 4. The Filmmaker's Rulebook: Quick Checklist

Before shipping any UI screen or component, run it through this audit:

| Check | Pass Condition | Red Flag |
| :--- | :--- | :--- |
| **Motivation** | Every animation, gradient, and border exists to communicate state or hierarchy. | "It looked too plain without it." |
| **Eyebrows** | Monospace tags and numbers are only used for genuine terminal output or serial numbers. | `01 // OVERVIEW - ACTIVE` above an H2. |
| **Telemetry** | Badges and status pills only appear for dynamic, critical, or non-default states. | Pulsing green dots on static things; `Verified` badges on internal apps. |
| **Leakage** | User-facing copy discusses the user's task, not the developer's tech stack or prompt history. | *"Processed client-side in browser"* or *"Built with modern React hooks"*. |
| **Copy Voice** | Direct, plain-spoken, functional nouns and verbs. | *Elevate, Unleash, Supercharge, Seamless, Intuitive, Empower*. |
| **Containers** | Whitespace and type contrast structure the layout. | 12 identical rounded bordered cards on a rigid grid. |
| **Iconography** | Clean, monochrome or single-palette icons with dedicated functional meaning. | Emojis (`✨`, `🚀`, `🔥`) decorating headers and buttons. |

---

### 5. Summary Rule

> **If a design choice only exists to announce that the creator knew how to make it, delete it.**
>
> Build tools that get out of the way. Make every pixel motivated.
