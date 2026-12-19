# Phase 9, step 3: review of every screen at 50,000 items

Status: a proposal for the owner. Nothing is built before the owner answers
the questions of section 7.

How to read it: sections 1, 2 and 7 are the ten-minute read. Open the
mock-ups next to them: [mockups/p9s3/index.html](mockups/p9s3/index.html).
Sections 3 to 6 and 8 to 10 are for the agents who build.

## Goals

- Every screen answers one question for one reader, on its first view.
- Every screen stays usable and fast with 50,000 items: no page lists all it
  has.
- The same few rules fix the same problems everywhere, so that the next
  screens are right without a new review.
- The owner sees the main screens before any code is written.

The data model does not change. No table, no column, no principle of
`docs/data-model.md` is touched. Some API calls gain paging and counts
(section 6).

## How the review was made

- The screens were captured on the scale seed: 50,023 items, 119,674
  relationships, 1.7 million open exposures. About 130 screens and states, at
  1440 px, and the main ones at 1024 px and 1920 px, with sign-in off and as a
  product owner.
- A script measured each screen: height, words, links, buttons, fields,
  overlaps, cut texts, text sizes, gaps, left edges, API calls and their
  sizes.
- I read the measures of every screen. I opened 33 of the 392 images: the
  main screens at the three widths. The verdicts on the secondary screens
  (forms, administration) come from their numbers, not from my eyes.
- The captures were made before the speed fixes of pull request #250. The
  times of the CVE list and of the software list may be better now.

## 1. Seven problems that repeat, and one rule for each

### 1.1 A page lists everything it has

Evidence:

- Item page of `demo-big-dc-1`, "All sections": 2,910 screens high, 415,839
  words, 34,705 links, 14,777 buttons, 14.5 MB, 2.4 s.
- The same item, tab Overview: 6.6 MB and 1.4 s. The page asks for all 7,371
  relations (1.8 MB) and the whole history (4.8 MB), then shows 5 lines of
  each.
- Item page of `demo-big-srv-0149`: 25.9 screens. Security tab of
  `demo-big-app-2271-metering-prod`: 30 screens, 1,038 links.
- CVE page: 10 screens. It lists 200 business services before the exposed
  items.
- End of support report: 7.6 screens, 201 links.

Rule: **a block inside a page shows at most 25 rows, with the total and a link
to the full list.** The full list shows 50 rows a page, searched by the server. A
container (datacenter, room, cluster, organization) shows counts by class,
never its members. The API never sends more rows than the page shows.

### 1.2 Everything has the same weight, and empty parts take room

Evidence:

- Item page of an application: 15 sections with the same title size. The
  first one is "Attributes: No attributes are recorded."
- Home of a product owner: 2.3 screens, 434 words, 37 links. "My items"
  repeats the names of "Needs your action". "Recent changes" is ten lines of
  the same import.
- Home with sign-in off: three blocks, two of them empty.

Rule: **the first view answers the reader's question in at most one screen
and a half. What is wrong comes first. An empty section is not drawn.** On an
item the first view says what it is, who owns it, what is wrong and what
depends on it.

### 1.3 Too many controls at once

Evidence:

- Item list: 58 form fields. The first row starts at 454 px of 900 at 1440
  px, and at 525 px at 1024 px.
- Search page: 55 fields over the same table as the item list.
- Item page of the datacenter: "Change" and "Remove" on each of the 7,371
  relations.
- Rights page: 503 fields. Lists page: 129 buttons.

Rule: **one search field and at most three filters are visible. The rest is
behind "Filters". Actions on rows (tick boxes, Change, Remove) appear only
after the person asks for them** ("Select", "Change or remove").

### 1.4 Cramped and not aligned

Evidence:

- Item page of an application: 59 different left edges and 10 different
  gaps (0, 1, 4, 8, 12, 14, 16, 20, 24, 32 px). Dashboard: 53 left edges.
- CVE list, at the three widths: each check box of the quick filters sits
  about 127 px to the left of its words. The script did not see it. The same
  happens on the Security tab of an item.
- At 1024 px the item page has two columns, and the main one is 368 px wide.
  "Remove" wraps under each relation and table headers are cut
  ("Organizati…").
- At 1024 px the top bar leaves 66 px to the search field of a product
  owner.
- The title "Records of the sources" touches the table above it (0 px).

Rule: **one left edge per page, gaps of 8, 16 or 32 px only, a label above
its field, a check box next to its words.** The item page has two columns
only from 1280 px.

### 1.5 Names are cut while there is room, and the page moves on hover

Evidence:

- Software list: 50 names of 50 are cut at 250 px, with 397 px free next to
  them. 12 of 30 rows change height (20 to 40 px) when the mouse passes.
- Dashboards: 5 labels are cut by a count of letters (30), not by the room.

Rule: **a name is cut only when its box is full, in the middle
(`demo-big-app-0993-cust…retrieval-prod`), and nothing changes on hover.**
The full name is in a tip and is what "copy" gives. A sentence, such as a
chart label, wraps instead.

### 1.6 The page flashes at each change of tab

Evidence:

- With 500 ms added to each API call, the word "Loading" stays 500 to 559 ms
  on every change of tab.
- A tab opened as a page makes 13 to 16 calls. The item page asks the same
  thing several times: the contacts three times, the relationship rules
  three times.

Rule: **what is on screen stays until the new content is ready. A loading
sign shows only after 300 ms. A tab loads its data once per visit.**

### 1.7 Numbers disagree, or are said several times

Evidence:

- Dashboard: five blocks count 49,946 items and two count 50,023. The
  difference is the 77 retired items. Nothing says so.
- Numbers have no separator: "1125 items", "2000000".
- CVE page: "Critical, 9.0" is written three times. Item list: "Active" on
  50 rows of 50, and the same date on each.

Rule: **one count per thing, with the same filter everywhere, and the filter
is said once.** Numbers have separators (49,946). A value that is the same on
every row is not a column.

## 2. Answers to the owner's remarks

| Remark of the owner | Answer | Mock-up |
|---|---|---|
| Too much on each screen | Rules 1.1 to 1.3. The item page of an application goes from 6 screens to about 1.5 | item-application, item-datacenter |
| What is "All sections" for? | For printing, and as start page with sign-in off. It is the page that weighs 14.5 MB. Proposal: remove the tab; "Print everything" moves to "More" (question 3) | item-application |
| Cramped, not aligned | Rule 1.4 | all |
| Names cut too early, unfold on hover | Rule 1.5 | item-list, cve-list |
| A loading screen at each tab | Rule 1.6. A static page cannot show it | none |
| Text over text on dashboards | See below | dashboard |
| Automate, make manual actions easy | The homes start with questions that take one click ("Yes, all 4") | home-product-owner |
| No SBOM upload on an item | The form is gone from the Security tab. The API stays | item-application |
| "Item at a date" needs a time line | First drawing in the Activity tab: months, days with a change, the change before and after, the differences | item-application |
| Most users are product owners | "My applications" is their home, with four links in the navigation (question 2) | home-product-owner |
| French later | Every label has room for a text 30% longer: labels above fields, text that wraps, no fixed width on a button | all |

### Text over text on dashboards

The script found no overlap. It could not: it leaves out a text that an
outer box cuts. I found one real case and three likely causes.

- Found: on the Vulnerabilities page of a product owner, the chart "Open
  exposures over time" cuts its left numbers. "2000000" shows as ".000000".
  The chart keeps 48 px for these numbers, and seven digits do not fit.
- Likely in the lab (not reproduced): a bar chart is one picture, 640 units
  wide, with 220 units for the labels. A label is cut at 30 letters, not by
  its width. A label in capitals, or with wide letters, is wider than its
  place and goes over the block on its left.
- Likely in the lab (not reproduced): the whole picture is scaled to the
  width of its block, text too. This gives 8 text sizes on one page. A
  browser with a minimum text size, or a zoom of the text only, makes the
  text bigger than its place. The capture used a browser with default
  settings.
- Likely in the lab (assumption): real names from vCenter or OpenShift are
  longer than the names of the seed.

The proposal removes the cause: a chart is plain rows (a label that wraps,
a bar, a number), not a scaled picture. A screenshot from the lab would
confirm which case the owner saw.

## 3. The main screens

Each screen has a mock-up of the same name in `mockups/p9s3/`. Each mock-up
ends with the empty, loading and error states, and says which numbers are
examples.

### 3.1 My applications (home of a product owner)

- First view: "To check", a short list of questions, each with its reason and
  its buttons. Then the person's applications, one row each: criticality,
  what it runs on, what to check, age of the last check. Why: a product owner
  comes to learn what is expected of them, and wants to be done quickly.
- Behind a click: the vulnerabilities, the servers one by one, all items the
  person owns.
- Goes away: the number tiles, "My items" (the same names again), "Recent
  changes" (it moves to each application), the starred blocks when empty.
- At scale: a product owner has a few applications (assumption: fewer than
  50). "To check" shows at most 5 lines, then "N more".
- States: nothing to check is one quiet sentence; a person who owns nothing
  is told who can make them owner; loading keeps the page shape; an error
  is in the place of the block that failed.

### 3.2 Home of an administrator

- First view: "Needs you" (stopped runs, late sources, failed jobs, records
  to link), then one line per source, then four numbers of the estate. Why:
  an administrator keeps the data coming in.
- Behind a click: each run, each job, the dashboards.
- Goes away: the page "To do" (the same counts on a second page), "Starred
  dashboards" and "Starred searches" when empty.
- At scale: "Needs you" shows at most 5 lines. Sources: the ones in error
  first, at most 10, then a link.
- States: nothing needs you is one sentence with the time of the last check.

### 3.3 Configuration items (the list)

- First view: one search field, Class, Organization, "Filters". With no
  search and no filter: 12 rows, one per class, with counts (items, no
  owner, past end of support, open vulnerability). With a search or a
  filter: the rows. Why: nobody reads 49,946 rows from A to Z; the first
  need is to choose a part or to find a name (question 1).
- Behind a click: the other filters and the conditions of the Search page
  ("Filters"), the tick boxes ("Select"), the other columns ("Columns").
- Goes away: the Search page as a second page with the same table; the
  columns Lifecycle (said only when not "Active") and Last update (from
  1920 px, or by "Columns"); the density switch on the list (it is in
  "Display").
- At scale: 50 rows a page, search by the server. The count is exact; when
  an exact count is too slow for a search, the page says "more than 10,000".
- States: a search with no result keeps the filters and offers "Clear the
  filters"; a reload keeps the old rows, dimmed.

### 3.4 An item, small (an application)

- First view: the name, its class and organization; on the side, owner,
  support team, criticality, lifecycle, last check, last change, each with
  its small edit button; in the middle, "To check", "Runs on" (one row per
  environment, with counts) and "If it stops" (the business services). Why:
  these are the four questions: what it is, who owns it, what is wrong, what
  depends on it.
- Behind a click: tabs Relations, Security, Sources, Activity. Their names do
  not change.
- Goes away: the tab "All sections" and its row of 15 links; the sections
  Attributes, Identifiers, Components, APIs, Linked records when empty; the
  table of contacts (owner and support team are on the side); the SBOM form.
- Relations: groups with their count, 10 rows each, then a link to the list.
  The graph is offered up to 50 items; above that the page gives counts
  first. Today a graph of 149 items is drawn, and nobody can read it.
- Security: one sentence, the 5 most urgent, the 3 upgrades that close the
  most, the number of libraries with a search field.
- Activity: the time line (step p9s7), then notes, files and tickets.
- States: a block that fails shows its own error; the rest stays.

### 3.5 An item, big (a datacenter)

- First view: the same side facts; "Holds" (7,371 items: a search field,
  counts by class and by room); "If it stops" (996 business services and
  19,935 items: bars by class, how many are critical, two buttons). Why: a
  container is read for its size and its reach, never row by row.
- Behind a click: the list of what it holds (the item list, filtered), the
  996 business services, the export of the owners.
- Goes away: the 7,371 rows of relations and their 14,765 buttons; the nine
  impact tables (19,935 rows); the 7,372 lines of history.
- Relations: 25 rows a page, with a search field and a class filter.
- Activity: one import is one entry, with its numbers. Its lines are one
  click away, in pages.
- At scale: the first view needs counts only. Today the two counts of the
  impact take 1.4 s each on this item; they must come under 300 ms.

### 3.6 Vulnerabilities (the list)

- First view: search, two filters, four quick filters on one line with
  their boxes; then one row per vulnerability with columns that line up:
  what closes it, what it reaches, items, services, severity, decision. Why:
  the reader compares numbers; today they are inside a sentence.
- Behind a click: the chart over time, the other filters, a second view "By
  upgrade" (question 4).
- Goes away: the line of the feeds when all is well (one warning when a feed
  is missing, late or in error); the column EPSS when no feed gives it.
- At scale: 50 rows a page, most urgent first. 965 ms at capture, to measure
  again after #250.

### 3.7 One vulnerability

- First view: what to do (the upgrade), who must act (the exposed items by
  owner group, 8 rows), business services at risk (4 bars by criticality).
  Why: a CVE page is opened to act and to tell others, not to read 250 rows.
- Behind a click: all groups, all services, all exposed items, the export of
  the owners.
- Goes away: the list of 200 business services, 45 of the 50 item rows, the
  severity said three times.
- Assumption: the mock-up groups by "team" because the organizations of the
  seed are named "Demo Team". Which group is right (organization, support
  team, owner) is part of question 4.
- At scale: about 2 screens instead of 10.

### 3.8 A dashboard

- First view: four numbers, then blocks of plain bars in two or three
  columns. Each label is a link to the items. Why: a dashboard is read in a
  few seconds, then left by a click on what looks wrong.
- Goes away: the seven links "See the items" (the labels are the links); the
  line chart (bars by month); the rules with zero errors (one line says how
  many).
- At scale: a block shows at most 12 rows, then "N others" as one row.
- Every block counts the same 49,946 items, and the header says that the 77
  retired items are left out (question 6).

## 4. Every screen

"Reader" uses the navigation profiles of today: product owner and operator
(profile Editor), security, data care, administrator. It says who has the
link, not who was seen to use it. Verdicts: keep, fold (same screen, less on
the first view), merge, remove.

### Home

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Home, Editor profile | product owner | What must I do for my applications? | Replace by "My applications" | p9s12 |
| Home, Security profile | security | What is urgent today? | Keep. The chart over time becomes rows, so its numbers are not cut | p9s5 |
| Home, data care and administrator | data care, administrator | What needs me? | Fold: "Needs you" first | p9s12 |
| To do | data care, administrator | The same counts | Merge into Home | p9s12 |
| Home, sign-in off | lab | none of its own | Keep as it is | none |

### Lists

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Configuration items | all | Where is this item? What is in this part of the estate? | Fold (3.3) | p9s17 |
| Search, and a search run | operator, data care | Which items match these conditions? | Merge into the list, behind "Filters" | p9s17 |
| Saved searches | operator, data care | Which searches did I keep? | Keep | none |
| Deleted items | administrator | What was deleted, and can it come back? | Keep | none |
| Software | security, operator | Where is this product or library installed? | Keep. Rule 1.5 (50 names cut of 50) | p9s5 |
| Software, one package | security | Which items have this package? | Keep | none |
| End of support | operator, product owner | What runs past its support? | Fold: 7.6 screens today; groups by product with counts, then pages | p9s8 |
| Possible duplicates | data care | Which items are the same thing twice? | Fold: 4 screens and 646 ms today; 25 a page | p9s17 |
| Locations | operator | Where is what? | Keep. Counts at each level, never members (rule 1.1) | p9s17 |
| Product models | data care | Which models do we know, and their dates? | Fold: 31 buttons; row actions after "Change" | p9s8 |
| Templates | data care | Which forms help to create items? | Keep | none |
| Patches, one patch | security | Which patches are missing? | Keep (empty in the seed, not judged) | none |

### Item page

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Overview | all | What is it, who owns it, what is wrong, what depends on it? | Fold (3.4, 3.5) | p9s4 |
| Relations, and its graph | operator, product owner | What is it linked to? | Fold: groups, 10 or 25 rows, graph up to 50 items | p9s4 |
| Security | product owner, security | What is open on it, and what closes it? | Fold; no SBOM form | p9s4 |
| Sources | data care | Where does each value come from? | Keep; lead with one sentence | p9s4 |
| Activity | all | What changed, when, by whom? | Fold: time line, one entry per import | p9s7 |
| All sections | lab, print | none of its own | Remove; "Print everything" in "More" | p9s4 |
| Item at a date | operator | What was it like on that day? | Merge into the time line | p9s7 |
| Edit, New, Copy | product owner, operator | forms | Keep. Rule 1.4 | p9s5 |
| "More" menu, delete dialog | product owner, operator | actions | Keep | none |

### Security

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Vulnerabilities | security, product owner | What must be fixed first? | Fold (3.6) | p9s18 |
| One vulnerability | security, product owner | What do I do, and who else must act? | Fold (3.7) | p9s18 |
| Feeds | administrator | Is the vulnerability data fresh? | Keep | none |

### Reports

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Dashboards (the list) | all | Which dashboards exist? | Keep | none |
| One dashboard | all | How is the estate doing? | Fold (3.8) | p9s5 |
| New dashboard, edit a dashboard | data care | forms | Keep. Not opened: 36 buttons on the edit page | p9s5 |
| Data quality | data care | Which rules fail, and where? | Fold: 2.6 screens; rules with no error in one line | p9s5 |
| One quality rule, new, edit | data care | forms | Keep | none |

### People

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Organizations, one organization | administrator | Who is where? | Keep. An organization shows counts of items, never the items | none |
| Teams, one team | administrator | Who is in this team? | Keep | none |
| People, one person | administrator | Who is this, what do they own? | Keep. "Owns" shows 10 rows and a link | p9s17 |
| The six forms (new, edit) | administrator | forms | Keep | none |

### Sources

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Sources, one source | administrator, data care | Is data coming in? | Keep | none |
| New source, edit a source | administrator | forms | Replace by the form of each connector | p9s6 |
| Mapping, test run, schedule | administrator | set-up of one source | Keep | p9s6 |
| Identification rules, reconciliation rules | data care | How are records matched, and who wins? | Keep | none |
| Sync review, records to link | data care | What could Cairn not decide alone? | Keep. Same shape as "confirm" | p9s13 |
| Sync runs, one run | data care | What did the last runs do? | Keep | none |
| Import (start, CSV, file) | data care | Load a file | Keep | none |
| Bulk update, bulk delete | operator, data care | Change many items | Keep. Reached from "Select" on the list | p9s17 |

### Administration

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Administration (index) | administrator | Where is this setting? | Keep | none |
| Data model | administrator | What classes and fields exist? | Keep | none |
| Lists of values | administrator | Which values may a field take? | Fold: 9.2 screens, 129 buttons; one list open at a time | p9s17 |
| Rights by role | administrator | Who may do what? | Keep. 503 fields: check at 1024 px | p9s5 |
| Access by organization | administrator | Who sees which organization? | Keep | none |
| Jobs | administrator | Did the night work run? | Keep | none |
| Uniqueness rules, API log, ticket tools, events, webhooks, triggers, date alerts | administrator | set-up and logs | Keep | none |
| Notifications, notification settings | all | What was I told, and how? | Keep | p9s14 |

### Shell and states

| Screen | Reader | Question it answers | Verdict | Step |
|---|---|---|---|---|
| Navigation | all | Where can I go? | Fold for a product owner: 4 links, not 15 (question 2) | p9s12 |
| Top bar | all | Find, scope, date, display | Keep. Below 1280 px the role is not written | p9s5 |
| Command palette, bell panel | all | Go fast; what is new | Keep. Not opened | none |
| Page not found, item not found, signed out, API error, empty search | all | What happened, what next? | Keep | none |

Two groups of screens fit no step of today. I propose two new steps:

- **p9s17, lists at scale**: the item list (groups, "Filters", "Select"),
  the merge of the Search page, the possible duplicates, the lists of
  values, the counts on containers outside the item page.
- **p9s18, vulnerability pages at scale**: the CVE list and the CVE page.
  It could wait for the Xray connector if the owner prefers (question 4).

## 5. Rules to change in the UI documents

These rules of today cause a problem the owner described. Each change is
made in the pull request of its step, not here.

| Document | Rule of today | Proposed rule | Step |
|---|---|---|---|
| `docs/ui-design.md`, item page | The tab "All sections" shows everything on one page. Print and sign-in off use it | No such tab. "Print everything" is an action in "More". Every mode opens on Overview | p9s4 |
| `docs/ui-design.md`, shell (ADR 0023) | While a page downloads, the shell hides the page being left and shows "Loading the page…" | The page being left stays until the new one is ready. A loading sign shows after 300 ms (`--delay-loading`) | p9s4 |
| `docs/ui-design.md`, DataTable | A long name is cut at a fixed width and unfolds on hover (`c-truncate`) | Rule 1.5. `c-truncate` is removed | p9s5 |
| `docs/design-system/layout.md`, DetailLayout | Two columns from 1024 px | Two columns from 1280 px. Below, the facts sit above the content | p9s5 |
| `docs/ui-design.md`, charts | A chart is one scaled picture; a label is cut at 30 letters | A bar chart is rows of label, bar and number. Text keeps its size and wraps | p9s5 |
| `docs/ui-design.md`, lists | Filters and tick boxes are always shown | Rule 1.3 | p9s17 |
| `docs/ui-design.md`, new rule | none | Rule 1.1: at most 25 rows inside a page; a container shows counts | p9s4 |
| `docs/ui-design.md`, new rule | none | Rule 1.7: one count, one filter, said once; separators in numbers | p9s5 |
| `docs/ui-design.md`, Home | Editor: tiles, a table, recent changes, "My items" | "My applications" (3.1) | p9s12 |

## 6. API changes and limits

Names only. Each is one SQL statement, as `docs/data-access.md` asks.

| Call | Change | Used by | Step |
|---|---|---|---|
| `GET /cis/{id}/summary` | New. Facts, counts of relations by type and class, what is wrong, the first business services. One call for the first view, in place of 16 | item Overview | p9s4 |
| `GET /cis/{id}/relationships` | Gains `type`, `class`, `q`, `limit`, `offset`. Today it sends all 7,371 rows (1.8 MB) | item Relations | p9s4 |
| `GET /cis/{id}/impact` | Gains `class`, `limit`, `offset`, and counts by class and by criticality. Today 7.9 MB and 2.3 s | item Overview, Relations | p9s4 |
| `GET /cis/{id}/impact?summary=true`, `GET /cis/{id}/criticality` | No change of shape. 1.4 s each on the datacenter today; under 300 ms | item Overview | p9s4 |
| `GET /cis/{id}/history` | Gains paging and one entry per import. Today 4.8 MB | item Activity | p9s7 |
| `GET /cis/groups?by=class` | New. Counts by class (later by organization or location) with the same filters as `GET /cis` | item list | p9s17 |
| `GET /me/applications` | New. The person's applications with what to check | My applications | p9s12 |
| `GET /vulnerabilities/detail` | Loses the full list of business services; gains counts by criticality | CVE page | p9s18 |
| `GET /vulnerabilities/owners` | New. The exposed items of one CVE, by owner group | CVE page | p9s18 |
| `GET /vulnerabilities?group=fix` | New, only if question 4 says yes | CVE list | p9s18 |
| `GET /dashboards/{code}/data` | One counting rule for every block | dashboard | p9s5 |

The goal of phase 9 is every screen under 1 s at p95 with 300 people. The
screens respect it with these limits:

- A first view makes at most 5 calls and receives at most 100 KB.
- Each call is one statement, under 300 ms at p95 on the scale seed.
- Every call that returns a list has `limit` (at most 100) and `offset`, and
  a search by the server. No call returns "all".
- A count that is too slow to make exact is given as "more than 10,000".
- Each new statement has a plan check on the scale seed.
- Assumption: 300 people means at most about 30 requests at the same
  moment. The load test of p9s2 holds the real number.

Breaking changes of the API (paging on three calls that had none) need the
owner's approval, as `AGENTS.md` says. Question 5 covers it.

## 7. Questions for the owner

**Answered on 2026-12-19: "All as recommended".** See
[phase9-usability.md](phase9-usability.md#answers-of-the-owner-on-the-mock-ups-2026-12-19).

1. **What does the item list show first?**
   A. Rows from A to Z, as today.
   B. Groups by class with counts when there is no search or filter; rows
   after a choice.
   C. Only the person's own part of the estate.
   I recommend B. A product owner has "My applications" for C.

2. **Does a product owner get a shorter navigation?**
   A. Four links (My applications, Configuration items, Vulnerabilities,
   Dashboards) and the switch "All pages".
   B. The 15 links of today.
   I recommend A. Product owner and operator share one profile today, so
   the page and the short navigation would show for a person who owns at
   least one application. Tell me if an operator needs another start page.

3. **Does "All sections" go away?**
   A. Yes. "Print everything" in "More" gives the same content on paper.
   B. Keep it for administrators only.
   C. Keep it.
   I recommend A. It is the heaviest page of the product, and a search in
   the page (Ctrl+F) over a whole item is the only use that is lost.

4. **Vulnerabilities: a view "By upgrade", and who must act?**
   A. Build the CVE list and page of the mock-ups now (new step p9s18),
   with the view "By upgrade".
   B. Build them now without "By upgrade".
   C. Wait for the Xray connector.
   I recommend B now, and "By upgrade" with real data from Xray. Please also
   say how "Who must act" groups the items: by organization, by support
   team or by owner. I recommend the support team, then the owner when
   there is no team.

5. **May row actions hide until asked, and may three API calls gain
   paging?**
   A. Yes: tick boxes after "Select", Change and Remove after "Change or
   remove"; `relationships`, `impact` and `history` return pages.
   B. Keep the actions always visible; page the API only.
   I recommend A. It costs one more click to people who change many rows a
   day, and it removes 14,765 buttons from one page.

6. **Do retired items count in the totals?**
   A. No, everywhere: 49,946, and each page says "77 retired items not
   shown".
   B. Yes, everywhere: 50,023.
   I recommend A. Today both numbers are on the same dashboard.

## 8. What goes away, and who may rely on it

| Change | What somebody may rely on |
|---|---|
| No "All sections" tab | Reading a whole item on one page; Ctrl+F over everything. "Print everything" keeps the content |
| No SBOM form on an item | A test by hand with a file. The API stays, and the source `sbom-upload` |
| Tick boxes after "Select" | People who select rows all day make one more click |
| "Change" and "Remove" after "Change or remove" | One more click to remove one relation |
| Columns Lifecycle and Last update off by default | People who sort by last update. "Columns" brings them back, and the choice is kept |
| Three visible filters | The filters of today stay, one click away. A filter in use is shown as a chip |
| Search is no longer a page of its own | Old links to `/search` must open the list with the same conditions |
| "To do" is no longer a page | Old links to `/todo` must open Home |
| Lists inside a page stop at 25 rows | Scrolling through all relations of an item. The list page does it, with search |
| One history entry per import | Seeing each line at once. The lines are one click away |
| CVE page without the full list of services | Reading all 200 names. The list page and the export keep them |
| Bars by month in place of the line chart | The shape of a curve over a year |
| Shorter navigation for a product owner | Links to Locations, Templates, People. "All pages" brings them back |
| Role not written in the top bar below 1280 px | Seeing one's role on a small screen. It stays in the menu of the person |
| Starred blocks hidden when empty | Learning that starring exists. The star stays on each dashboard and search |

## 9. Steps and proofs

This review adds work to steps that exist, and proposes two new ones. Each
line names its proof and the check it adds, so that the problem cannot come
back.

| Step | What this review adds | Proof | New check |
|---|---|---|---|
| p9s4 | Rules 1.1, 1.2, 1.6 on the item page; `summary`; paging of `relationships` and `impact` | Browser test on `demo-big-dc-1`: first view in 5 calls and 100 KB at most, 2 screens high at most, no table over 25 rows. Screenshots at 1024, 1440, 1920, light and dark | A test reads the OpenAPI file and fails for a list call with no `limit`: "add `limit` (at most 100) and `offset`; a page never gets a full list" |
| p9s4 | Tabs without a flash, in the shell too | Browser test with 500 ms added to each call: the old content is on screen until the new one is, and no loading sign shows before 300 ms | The same test runs on every page with tabs |
| p9s5 | Rules 1.4, 1.5, 1.7; charts as rows; DetailLayout from 1280 px | Browser check on every screen at three widths: no text leaves its block (cut texts included, which the script of today leaves out), no text cut while there is room, nothing changes size on hover | A lint rule: a margin, a gap or a padding uses a spacing token, "use `--space-2`, `--space-4` or `--space-8`". The browser check runs again with every label made 30% longer |
| p9s5 | One counting rule | API test: the total of each dashboard block equals the total of the header | The same test |
| p9s7 | Time line in the Activity tab; one entry per import; "item at a date" merged | Browser test on an item with many changes; plan check of `history` on `demo-big-dc-1` | none |
| p9s12 | "My applications"; "Needs you" for an administrator; short navigation; "To do" merged | Browser test as a product owner with three applications, and as a person who owns nothing; screenshot at three widths | A test: the home of each profile is one screen and a half high at most on the scale seed |
| p9s13, p9s14 | The questions with one-click answers use the list "To check" of p9s12 | As in their own design | none |
| p9s17 (new) | Item list by class, "Filters", "Select", merge of Search; duplicates and lists of values folded | Browser test: with no filter the page shows 12 groups; a search shows rows; the first row is above 320 px at 1440 px; old `/search` links open the list. Plan check of `groups` | A test: a list page shows at most 4 filter fields before "Filters" |
| p9s18 (new) | CVE list and page of the mock-ups | Browser test on `CVE-2090-002540`: the page is 3 screens high at most and starts with "What to do". Plan check of `owners` | none |

## 10. Risks, and what is not sure

- I could not open the mock-ups in a browser. They use plain HTML and CSS,
  and the tabs and the dark theme work without script. They must be looked
  at before the owner sees them.
- Many numbers in the mock-ups are examples, because the seed has no
  application with many links (the biggest has 5 relations). Each mock-up
  says which ones.
- The item list of a product owner was not captured: the capture shows the
  Home page in its place. Its review is from the list with sign-in off.
- The causes of "text over text" in the lab are likely, not proven. Only the
  cut numbers of one chart were seen.
- Rule 1.1 changes three API calls in a way that breaks a client that reads
  all rows. Cairn's own UI is the only client known to me.
- "My applications" needs to know that a person is a product owner. The
  proposal ("owns at least one application") avoids a new role, and may be
  wrong for an operator who also owns an application.
- Step p9s4 was already large. With the paging of the API it may need two
  pull requests: the API first, then the page.
