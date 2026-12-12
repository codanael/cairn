# ADR 0059: Dashboards are widgets over queries, computed as the caller in one statement

- Status: proposed
- Date: 2026-12-11

Number: the design of phase 6 does not name an ADR for dashboards. Steps
take the next free number when they merge, so this ADR takes 0059.

## Context

Roadmap item 6.6, step 11 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.0, 3.4 and 6).
Managers and the security team want a page of counts: items by class, by
organization, by lifecycle, by criticality, by end of support, the data
quality errors. Dashboards are shared between units, so a number must never
count an item that the reader may not read. Some choices are hard to change
once dashboards are stored and shared.

## Decision

### A dashboard is a definition, never stored numbers

`reporting.dashboard` (migration 0066) stores a name, a description, the
owner, who sees it, and a JSON list of at most 12 widgets:

| Kind | Shows | Defined by |
|---|---|---|
| `count` | the number of items | `query` (a query of the filter engine) or `saved_query` (the code of a saved search) |
| `groups` | the number of items per value of a field | a query, `group_by`, `top` (1 to 20, default 10; the rest is "Other"), `chart` (`bars` or `line`) |
| `list` | the first rows of a query | a query with its columns and sort, `rows` (1 to 20) |
| `quality` | the errors per data quality rule at the last run | `category` (optional) |

`group_by` takes the class, the organization, a list value (lifecycle, end
of support status, an enum or lookup attribute), the criticality, a yes or
no attribute, the product model or the operating system, and a date field
(grouped by month, in UTC). Text, numbers and references to items do not
group: a bar per value is not readable, and a reference would name items.

### Built by the engine, run as the caller

The module `cmdb` publishes two new engine functions:
`cmdb.search_groups(query, group_by, top)` and `cmdb.search_count(query)`.
The statement of the groups (`cmdb.filter_group_sql`) is built on a new mode
of `cmdb.filter_sql`, `hit` (the items of the query, no order, no limit).
The rules of ADR 0052 stay whole: the group field is resolved by
`cmdb.filter_field` from the metamodel, the values stay in `$1`, the number
of groups is `$2`, and the text holds only fixed words, codes and labels
read from the metamodel.

`GET /dashboards/{code}/data` is one statement:
`reporting.dashboard_data_json` reads the dashboard and computes each
widget with these functions, as the caller. So:

- two people who open the same shared dashboard see different numbers, each
  those of the items they may read (row level security of migration 0016);
- a group by organization gives a scoped caller only the organizations of
  their items, with the names read through `party.organization_info` as the
  caller;
- a widget that names a saved search runs that search's query only if the
  caller may open the search; a private search of the owner is never read
  for another person.

No cache: a cache is the classic place for a leak between units, and the
seeded Overview takes about 50 milliseconds on the large seed.

### One widget that fails does not hide the others

Each widget is checked (`reporting.widget_problem`) and computed in its own
block: a widget that names what the model no longer has, a saved search that
is gone or not shared with the caller, or a stored definition of a bad
shape gives `needs_fix` and a plain message (the messages of the engine
never hold data values). The other widgets still show. A time limit of 15
seconds (`CAIRN_DASHBOARD_TIMEOUT_MS`) stops the whole request with 503.

### Rights, as for saved searches

The trigger `dashboard_0_rules` applies the rules of ADR 0055, also to a
direct SQL write: every role may make private dashboards (the read-only
roles too); sharing with an organization needs a role that may write and
write access to it; sharing with everyone needs an administrator; only the
owner or an administrator changes or deletes a dashboard. The owner comes
from the change set. Widgets must run when saved. Shared dashboards keep
versions in `reporting.history`. Row level security has the policies of
`reporting.saved_query`. No SECURITY DEFINER function.

### The editor and the writes through the API (step 12)

Migration 0067 adds what the API calls to write dashboards:
`POST /dashboards`, `PATCH` and `DELETE /dashboards/{code}`, and
`PUT`, `DELETE /dashboards/{code}/favourite`. They call functions of
`reporting` that write as the caller; the trigger `dashboard_0_rules` stays
the one place that checks the rights. The code of a new dashboard comes
from its name, as for a saved search.

`POST /dashboards/preview` computes widgets that are not saved, with the
same function as `GET /dashboards/{code}/data` (`reporting.widgets_json`),
as the caller. It writes nothing. The editor shows the numbers before a
save.

These calls carry their own OpenAPI mark, `x-cairn-own-dashboard`: every
role passes the role check (read-only roles make their own dashboards and
stars), and the log of API calls keeps them, the preview too. A mark of its
own, and not `x-cairn-own-settings`, so that each list of routes that
readers may call stays pinned by its own test.

Stars on dashboards use the table of stars of saved searches
(`reporting.favourite`, kind `dashboard`, with `dashboard_id`), as the
design names one table of stars. Its primary key becomes an id, with one
unique index per kind. Row level security lets a person star only a
dashboard they may read, and only for themselves. The starred dashboards
come first in the list, and under "My dashboards" on the item list, next to
"My searches": the first page of Cairn stays the item list, and the menu of
every page does not call the API.

### Seeded: "Overview"

One dashboard, `overview`, shared with everyone and owned by Cairn (an
administrator may change it): the items, by class, by organization, by
lifecycle state, by criticality, by end-of-support status, added per month,
and the data quality errors by rule.

### Charts are plain SVG

Horizontal bars in one colour with the number at the end of each bar, and a
line for counts per month. Each chart has its numbers in a table (hidden
for bars, under "The numbers of each month" for a line), so nothing is told
by colour alone. No chart library, no pie charts, no animation.

## Consequences

- A shared dashboard reveals its name, its description, the name of its
  owner and the values typed in its widgets' queries, as a shared search
  does; never a number of items the reader may not read.
- Every open of a dashboard runs its queries. A dashboard of 12 heavy
  widgets on a large estate can reach the time limit; the queries then need
  a class or a condition.
- A line of months shows the months that have items; a month with none has
  no point (the table says the same).
- Every person may make dashboards with the editor (step 12). A preview
  runs the queries of every widget, as opening a dashboard does, under the
  same time limit.
