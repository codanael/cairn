# Cairn phase 6: search, data quality and reporting

High level design. No code. Date: 2026-12-11. Status: proposal for the owner.

Based on the worktree `/home/user/wt-p810` (branch `q/api-map`: all of main
plus roadmap items 8.1, 8.2 and 8.10; migrations up to 0055, ADRs up to
0051). New migrations start at 0056 and new ADRs at 0052.

The iTop gap analysis (`docs/research/itop-feature-comparison.md`) is not in
this worktree. This design uses the rows that `docs/roadmap.md` names in
brackets for each item.

Words used here:

- **Filter**: a condition on items, written as JSON. "Lifecycle is active
  and the OS family is Linux" is a filter.
- **Query**: a filter plus what to show: the class, the columns, the sort
  order and the options. A saved search is a query with a name.
- **Engine**: the part that checks a query and turns it into SQL.
- **Rule** (data quality rule): a query that finds items that are wrong.
  The roadmap calls it an "audit rule".
- **As of a date**: the CMDB as it was at a past moment.

---

## 0. Summary

- **One engine, in the database.** A query is a JSON document. A set of SQL
  functions (`cmdb.filter_*`) checks it against the metamodel and builds one
  SQL statement, which runs as the caller. Python only checks the shape and
  the size of the JSON. Section 2.2 explains why the database is the right
  place under our rules. This is the main decision of the phase and needs
  ADR 0052 and the owner's approval (question 1).
- **No user value ever enters the SQL text.** The built statement gets the
  whole filter as one parameter and reads each value from it by its
  position. Field names come from the metamodel tables, not from the input.
- **Tenancy needs no new mechanism.** The engine functions run with the
  rights of the caller (no SECURITY DEFINER). A scoped caller runs as
  `cairn_scoped`, so the policies of migration 0016 filter every search,
  export, saved search and dashboard. The owner organization is a normal
  field: a filter, a column, a sort key and a group.
- **Search inside attributes** uses `pg_trgm`, which is already installed
  (migration 0006): one expression index on the text of the name and the
  attributes. No new column on `cmdb.ci`, so history does not grow.
- **Export** to CSV and Excel streams the rows of one statement. The Excel
  file is written by a small writer of our own (standard library `zipfile`).
  No new dependency. No export job and no stored file in this phase.
- **A new module `reporting`** (package `cairn.reporting`, schema
  `reporting`) owns saved searches, favourites, data quality rules with
  their results, and dashboards. The name `audit` is taken: the module
  `cairn.audit` is the log of API calls (ADR 0014). So the code and the
  screens say "data quality rules".
- **Data quality rules run in the worker**, every night and on demand. The
  worker sees the whole CMDB, so a result is the truth. Each result row
  carries the organization of its item, and a policy filters it, like the
  exposures of phase 5.
- **Past state is read from the history tables that exist.** A version of
  `cmdb.ci_history` holds a full snapshot and its period. One new index per
  history table makes "valid at date T" fast. The same engine filters the
  past. The history policies of migration 0016 already apply.
- **Dashboards are widgets over queries**: a count, a count per group, a
  short list. One statement computes all widgets of a dashboard, as the
  caller. Charts are plain SVG, as the vulnerability trend is today.
- **Bulk changes are one statement in one change set**, all or nothing, with
  a preview first. The triggers that exist check rights, write scope, the
  model and the uniqueness rules, and write history.
- No new dependency, no new PostgreSQL extension, no new SECURITY DEFINER
  function, no new service. 16 pull requests. Search works after step 4.

### Facts found in the code that shape the design

| Fact | Where | Effect on the design |
|---|---|---|
| `GET /cis` has seven fixed filters, built from constant fragments (`list_cis_sql`); tests use the constant `store.LIST_CIS` | `src/cairn/cmdb/store.py`, `api.py`, `tests/test_tenancy_rls.py` | `GET /cis` stays as it is. The engine is a new endpoint next to it. |
| Rule 2: one request, one statement. Rule 5: values are always parameters | `docs/data-access.md` | A saved search is stored in the database, so the statement that runs it must also read it. This decides where the engine lives (section 2.2). |
| No function called by a request builds SQL text today (`execute` appears only in two migrations) | `src/cairn/migrations/` | The engine is the first. It gets strict rules, an ADR and its own test suite. |
| Attributes live in `ci.attrs` (JSONB). `attr_def` has 18 data types. Codes match `^[a-z][a-z0-9_]*$` | migrations 0002, 0019 | Operators are chosen by data type. Codes are safe to quote. |
| `ci_attrs_gin` (GIN, `jsonb_path_ops`) and `ci_name_trgm_idx` exist; `pg_trgm` and `ltree` are installed | migrations 0002, 0006 | "Equals" on an attribute can use the GIN index. Text search needs no new extension. |
| `attr_def.is_indexed` is a flag only: nothing creates an index from it | migration 0002 | Phase 6 does not depend on it. See question 12. |
| `ci_history` and `ci_rel_history` hold `snapshot`, `valid_from`, `valid_to`, and the owner at the time (`org_id`, `source_org_id`, `target_org_id`) with policies | migrations 0002, 0016 | Past state needs no new data, only an index. Tenancy of the past is already right. |
| The history trigger stores `to_jsonb(new)`: every column of `cmdb.ci` is in every version | migration 0002 | No "search text" column on `cmdb.ci`. An expression index instead. |
| A worker runs as the owner of the tables; a handler can also open a transaction "like a request" | `src/cairn/jobs/registry.py` | Rules run as the owner (whole CMDB). No definer function is needed. |
| The leak suite calls every GET of `openapi.json` and knows only some path parameters | `tests/test_tenancy_rls.py` | New GET paths use only `code`, `name` or `ci_id`. Other ids go in the query string. |
| The policy test looks only at the schemas it knows | same file | The schema `reporting` gets its own test file with the same checks, as `vuln` did. |
| The log of API calls keeps every POST, without the body | `src/cairn/audit/log.py` | Search by POST is marked as a read and is not logged. Exports and bulk changes are logged. |
| Roles `risk-manager`, `rssi` and `it-manager` have `can_write` false | migration 0011 | They are the main users of saved searches and dashboards. Saving a private search must be allowed for them (question 4). |
| The item list and the item page are in the first download (400 kB, budget 450) | `ui/src/app/app.routes.ts`, ADR 0023 | Every new screen is a lazy page. The list page gets links only. |
| The vulnerability trend is drawn as plain SVG, with no chart library | `ui/src/app/vuln-trend.ts` | Dashboard charts do the same. |
| CSV import: 20,000 rows, 10 MiB, columns `class`, `name`, `organization`, attribute codes, `identifier:<kind>`; `apply` flag for a dry run | `src/cairn/cmdb/csv_rows.py`, `api.py` | The CSV export uses the same column names, so a file can be exported, edited and imported. Bulk calls use the same `apply` flag. |
| 2,000 items in one update take about 3.7 seconds with all triggers | `docs/data-access.md` | Bulk changes are limited to 2,000 items per call. |
| Deleting an item soft-deletes its relationships in the same change set; deleted items can be restored | migrations 0004, 0031 | Delete is reversible. The preview shows what the cascade will do. |

---

## 1. What exists today

Phase 6 builds on these parts. Nothing here is replaced.

| Part | Where | Use in phase 6 |
|---|---|---|
| Metamodel as data: `ci_class` (tree, `ltree`), `attr_def`, view `class_attr_effective`, `rel_type`, `rel_rule`, `rel_attr_def`, `lifecycle_state` | migrations 0002, 0019, 0023 | The engine checks every field of a filter against these tables. |
| Items: `cmdb.ci` with columns (name, class, lifecycle, `org_id`, criticality, product model, OS model, dates) and `attrs` JSONB | migrations 0002, 0014, 0017, 0020 | The fields of a filter. |
| Relationships: `cmdb.ci_rel`, indexes `ci_rel_out` and `ci_rel_in` | migration 0002 | Conditions on linked items. |
| Identifiers: `cmdb.ci_identifier` with a normalized value, index `(kind, normalized)` | migration 0022 | Filter and search on serial numbers, host names, MAC addresses. |
| Contacts: `party.ci_contact` (person or team with a role on an item) | migration 0017 | "Owned by team X" as a condition. |
| Lookup lists and product models, end-of-support status | migration 0020 | Fields `product_model`, `os_model`, `eol_status`. |
| List of items: `GET /cis` with `q`, `class`, `organization`, `criticality`, `product_model`, `eol_status`, `include_obsolete`, page by `limit` and `offset` | `cmdb/api.py`, `store.list_cis_sql` | Stays. Its fragments show the pattern the engine follows on a larger scale. |
| Reports with fixed SQL: end of support, duplicates, single points of failure | `cmdb/store.py` | Stay. Later they can be shown as dashboard widgets. |
| History: `cmdb.ci_history`, `ci_rel_history`, `ci_identifier_history`, `change_set` | migrations 0002, 0010, 0022 | Past state. History of bulk changes. |
| Tenancy: `rights.set_caller`, role `cairn_scoped`, policies, `rights.read_orgs()`, `party.organization_info`, `party.organization_subtree()` | migrations 0014 to 0016 | Every read of phase 6 goes through them. |
| Rights per role, class and action, checked by triggers (`CMD03`) | migration 0011, ADR 0013 | Bulk changes, copy and templates are checked with no new code. |
| Jobs: `jobs.job`, `jobs.job_schedule`, the worker, `@register` | migration 0009, ADR 0010 | The nightly run of the rules. |
| CSV import, plain and mapped | migrations 0008, 0038 | Column names for the export. A second way to change many items. |
| Daily counts for a trend: `vuln.exposure_daily` and the job `vuln.snapshot` | migrations 0046, 0049 | Same pattern for the daily counts of rule errors. |
| Soft delete, restore, "Deleted items" page | migration 0031 | Bulk delete can be undone item by item. |
| Lazy pages, plain SVG charts, generated API client | `ui/` | All new screens. |

---

## 2. The filter engine (6.1)

### 2.1 The JSON format

A query has a few top keys. Only `where` is a tree.

| Key | Meaning |
|---|---|
| `v` | Version of the format. `1` now. Stored queries keep it, so the format can change later. |
| `class` | A class code. Subclasses are included. Optional: without it, all classes. |
| `where` | The filter: a condition, or a group of conditions. |
| `text` | Words to find in the name, the attributes and the identifiers (section 2.6). |
| `columns` | The fields to return, in order. A default list when missing. |
| `sort` | Up to 3 fields with a direction. Name when missing. |
| `include_obsolete` | Also items in an obsolete lifecycle state. False when missing, as in `GET /cis` (ADR 0027). |
| `at` | A date and time: answer as of that moment (section 5). |

A condition is one of these four forms:

- **A field test:** `{"field": "attr:os_family", "op": "in", "value":
  ["linux", "unix"]}`.
- **A group:** `{"and": [ ... ]}`, `{"or": [ ... ]}` or `{"not": { ... }}`.
- **A link test:** `{"rel": "runs_on", "direction": "in", "where": { ... },
  "link": { ... }, "count": {"op": "ge", "value": 1}}`. It is true when the
  item has such relationships. `where` is a filter on the item at the other
  end. `link` is a filter on the attributes of the relationship (ADR 0025).
  `count` is optional; without it, "at least one".
- **A contact test:** `{"contact": "owner", "party": "<id>",
  "members": true}`. True when that person or team has that role on the
  item. With `members`, a person also matches through a team they are in.
  Without `party`: "has any contact with this role".

`direction` is `out` when the item is the source of the relationship (the
item "runs on" something) and `in` when it is the target (something "runs
on" the item). The screen shows the labels of the relationship type
("runs on", "hosts"), not these words.

Example: active servers that run an application owned by team X. In the
seeded model an application instance runs on a host, and an application
contains its instances.

```json
{
  "v": 1,
  "class": "server",
  "where": {"and": [
    {"field": "lifecycle", "op": "eq", "value": "active"},
    {"rel": "runs_on", "direction": "in", "where":
      {"rel": "contains", "direction": "in", "where":
        {"contact": "owner", "party": "<id of team X>"}}}
  ]},
  "columns": ["name", "organization", "attr:os_family", "eol_status"],
  "sort": [{"field": "name", "dir": "asc"}]
}
```

### 2.2 Where is the query turned into SQL: Python or the database?

Three options were compared.

| Option | For | Against |
|---|---|---|
| **A. In the database** (chosen): PL/pgSQL functions read the JSON, check it against the metamodel tables and build the statement, which they run with `execute ... using`. | One statement per request, even when the query is stored: the statement reads the saved search, the rule or the dashboard and runs it. The check against the metamodel and the search see the same data, in the same snapshot. One engine for requests, the worker and psql. The types of attributes are known exactly, so casts are exact. | Dynamic SQL inside the database is new in Cairn and is where injection could hide. A function hides its plan (rule 7). PL/pgSQL is harder to type-check than Python. |
| B. In Python, with `psycopg.sql`. | Typed Python, easy unit tests. Rule 5 names `psycopg.sql` for query parts that depend on input. | Python needs the metamodel (to know types) and, for a saved search, the stored query. That is one or two more statements before the real one, which breaks rule 2. A cache of the metamodel in each API pod can be stale after a change of the model. The worker and the dashboards would each need the same Python path. |
| C. No dynamic SQL: one function that tests each row against the JSON. | No injection risk at all. | It cannot use any index and runs PL/pgSQL for every row and every linked row. Too slow at 100,000 items. |

Why A fits the rules:

- **Rule 2 (one request, one statement).** Phase 6 is mostly about queries
  that are *stored*: saved searches, rules, widgets. "Run saved search X"
  must read X and run it. Only the database can do both in one statement.
- **Rule 3 (logic goes where it fits).** Checking fields against
  `attr_def` is a join with metamodel tables. That is set-based work on
  data the database owns.
- **Rule 5 (values are always parameters).** Kept, and made stricter
  (section 2.8). The rule names `psycopg.sql` for SQL built in Python; this
  design builds no SQL in Python at all.
- **Rule 13 (every read follows the read scope).** The functions are
  SECURITY INVOKER. The built statement runs as the caller, so the policies
  apply. Nothing is added to the list of definer functions.
- **Rule 7 (plan checks).** A function `cmdb.filter_sql(query)` returns the
  built text without running it. Tests and reviewers explain that text on
  the large seed. Only administrators may call it through the API.

Python still has a job: a Pydantic model checks the shape of the JSON
before the database sees it (known keys, known operators, depth, counts,
size). So a bad query is refused twice.

### 2.3 The functions

All in the schema `cmdb`, owned by the module `cmdb`, all SECURITY INVOKER,
each under about 100 lines (rule 9).

| Function | What it does |
|---|---|
| `filter_fields(class)` | The fields a filter may use for a class, with type, operators and label. Feeds the screen. |
| `filter_check(query)` | Returns a list of errors in plain words ("the class server has no attribute os_famly"), or nothing. Builds no SQL. |
| `filter_where(query)` | The heart: builds the condition text for the alias `c`. Calls itself for groups and link tests. |
| `filter_sql(query, mode)` | The full statement text for a mode: page, count, groups, ids, rows. For plan checks and tests. |
| `search_json(query, limit, offset)` | Runs a page: total, items with the chosen columns. The answer of the search endpoint. |
| `search_rows(query, max)` | Returns rows, one JSON array of cells per row. For exports. |
| `search_groups(query, group_by, top)` | Counts per value of one field. For dashboards. |
| `search_ids(query, max)` | The ids only. For bulk changes and rules. |

Errors of a query use SQLSTATE `CMD01` (422) with a plain message that
names the field of the query, never a value of the data.

### 2.4 Fields and operators

Fields of an item:

| Field | Type | Notes |
|---|---|---|
| `id`, `name` | id, text | |
| `class` | class code | `eq` and `in` include subclasses. |
| `lifecycle` | list value | From `lifecycle_state`. |
| `organization` | organization id | With `"subtree": true`, also the organizations below. |
| `criticality` | list value | critical, high, medium, low; compared by rank (`cmdb.criticality_rank`). |
| `product_model`, `os_model` | model id | |
| `end_of_support` | date | `cmdb.ci_end_of_support`. |
| `eol_status` | list value | ended, ending soon, supported, unknown. |
| `created_at`, `updated_at`, `last_seen_at` | timestamp | |
| `attr:<code>` | by `attr_def.data_type` | The same name as in the claims of ADR 0030. |
| `identifier:<kind>` | text | Compared on the normalized value (ADR 0024). |

An attribute code is resolved inside the class of the query: on the class,
its parents and its subclasses. Without a class, any class. If the same
code has two different data types in that set, the query is refused with
"choose a class".

Operators by type:

| Type | Data types | Operators |
|---|---|---|
| Text | string, text, url, email, phone, markdown, mac, name, identifiers | `eq`, `ne`, `in`, `contains`, `starts_with`, `ends_with`, `is_set`. Case is ignored. |
| Number | int, decimal | `eq`, `ne`, `lt`, `le`, `gt`, `ge`, `between`, `in`, `is_set`. |
| Date and time | date, timestamp | `eq`, `lt`, `le`, `gt`, `ge`, `between`, `is_set`, and two relative ones: `older_than` and `within_next` with an ISO 8601 duration (`P30D`). |
| Duration | duration | `lt`, `le`, `gt`, `ge`, `is_set`. |
| Yes or no | bool | `eq`, `is_set`. |
| List value | enum, lookup, lifecycle, criticality, eol status | `eq`, `ne`, `in`, `is_set`. |
| Network | ip, cidr | `eq`, `in_subnet`, `is_set`. |
| Reference | ci_ref, organization, model | `eq`, `in`, `is_set`. |
| JSON | json | `is_set` only. |

The relative date operators matter for stored queries: "not seen for 30
days" must mean 30 days before *the run*, not before the day it was saved.

Other modules may add fields later (for example "has an open vulnerability
with a known exploit" from `vuln`). The engine keeps one place for this: a
field is a name plus a published SQL function of the other module. No such
field is built in phase 6 (question 10).

### 2.5 Linked items

- A link test becomes `exists (...)` on `cmdb.ci_rel` joined to the other
  item, with the filter of `where` applied to that item. The indexes
  `ci_rel_out` and `ci_rel_in` serve it.
- With `count`, it becomes a count compared with a number ("at least 2
  hosts", "no instance at all" is `{"not": {"rel": ...}}`).
- Link tests can be nested 3 levels deep. That covers "servers that run an
  instance of an application owned by team X".
- "At any depth" (everything that depends on X) is not a filter. The impact
  and dependency walks (ADR 0022) stay their own views. See question 11.
- **Tenancy.** A scoped caller sees a relationship only when they see both
  ends. So "servers without an application" may list a shared server whose
  applications belong to other units. This is right for a search ("the CMDB
  as you see it"), and the screen says so in one line when read isolation is
  on. The data quality rules do not have this limit (section 3.3).

### 2.6 Search inside attributes

People search for a part of a host name, an IP address or a serial number.
That is a substring search, not a search by language words. So the design
uses trigram indexes, not `tsvector`.

- One immutable function `cmdb.ci_search_text(name, attrs)` gives the lower
  case text of the name and of all text, number, address and list values of
  `attrs`.
- One index: GIN with `gin_trgm_ops` on that expression, for live items.
  No new column, so no new data in every history version.
- One more trigram index on the lower case value of `cmdb.ci_identifier`.
- `"text": "db-prod 10.1."` is split into words (at most 5). An item
  matches when every word is found in its search text or in one of its
  identifiers. Each word must have at least 3 characters to use the index;
  shorter words work but scan.
- Per attribute, `contains` on `attr:<code>` gives the precise form
  ("the description contains oracle").
- Not searched in phase 6: labels of lookup values (the stored value is),
  names of contacts, attached files (phase 7).

When the function changes, its index must be rebuilt in the same migration.

### 2.7 Sorting, paging, limits and cost guards

- **Sort:** up to 3 fields, each `asc` or `desc`, empty values last. The id
  is always added at the end, so the order is stable. Text sorts without
  case. A sort on an attribute casts by its data type.
- **Paging:** `limit` (1 to 200) and `offset` (up to 10,000), with the exact
  total in the same statement, as `GET /cis` does. Past 10,000 the answer
  says "narrow the search or export".
- **Shape limits**, checked by Pydantic and again by the engine: 32 kB of
  JSON, 50 conditions, 3 levels of link tests, 5 levels of groups, 200
  values in one `in`, 30 columns.
- **Time limit:** the set-up statement of the session also sets a local
  `statement_timeout`: 10 seconds for a page, 60 for an export, 15 for a
  dashboard. A query that is too slow ends with a plain message (503 with
  "this search takes too long; add a class or a condition").
- **Exports** have a row limit and at most 2 run at a time per API process
  (section 3.1).
- **JIT is off** in the engine functions, as in the `vuln` read functions:
  the planner otherwise compiles short queries for half a second.
- **Plan checks** (rule 7) on the large seed and on the 100,000 items of the
  reconciliation scale test: a filter on a column, on an attribute with and
  without the GIN index, a 3-level link test, a text search, each as the
  owner and as a scoped caller.

### 2.8 Safe from SQL injection

The engine follows five rules. ADR 0052 records them, and a test keeps each.

1. **Values stay in the parameter.** The built statement is run with the
   query JSON as its only parameter (`$1`). Where a value is needed, the
   text holds a path into that parameter, such as `$1 #>> '{where,and,0,
   value}'`. The path is made of fixed key names and of positions that the
   engine counts itself. PostgreSQL plans the statement with the parameter
   known, so indexes are used as with a constant.
2. **Names come from the metamodel, not from the input.** The engine looks
   up the attribute, the relationship type, the identifier kind and the
   class in their tables and writes the code *it read there*, quoted with
   `format('%L')`. Types and classes are written as ids. A name that is not
   in the tables is an error before any text is built.
3. **Everything else is a constant.** Operators, sort directions and group
   words are chosen with `case` from fixed lists.
4. **Run as the caller.** No SECURITY DEFINER, so even a flaw could only
   read what the caller may read anyway. The search functions never write.
5. **A hostile test set.** For every position of the format (value, field
   name, operator, class, sort, column, key name), tests send quotes,
   comment signs, `$1`, very long strings and wrong types. They check that
   the answer is an error or a normal result, and that the text from
   `filter_sql` holds nothing of the input except codes that exist in the
   metamodel.

### 2.9 API and screens of 6.1

| Endpoint | Use |
|---|---|
| `POST /search/cis` | Body: the query, `limit`, `offset`. Returns the total and a page. A read: not in the log of API calls. |
| `GET /classes/{code}/filter-fields` | The fields, types and operators for a class. |
| `POST /search/check` | Checks a query and returns the errors in words. For the screen while the user builds. |
| `GET /search/sql` (administrators) | The built text of a query given by `query=`, for plan checks. |

`POST /search/cis` is not a GET, so the leak suite does not call it. Its
test file runs the leak checks itself: every field, link tests towards
unit B, text search for names of unit B, sorting and counting.

**Screen "Search"** (lazy page `/search`, linked from the list page as
"More filters"):

- At the top: a class picker and a text box ("Find in names, attributes and
  identifiers").
- Under it: the conditions, one per line: field, operator, value. The value
  control fits the type: a list for list values, a date field, an
  organization picker, a number box. "Add a condition" adds a line. A group
  ("any of these") is an indented block. "Linked item" adds a block with
  the relationship label and its own conditions.
- Under the conditions: a plain sentence that reads the filter back
  ("Servers where lifecycle is Active and that host an application
  instance ...").
- The result table with "Choose columns", sort by a click on a header, and
  the total. Actions above it: "Export", "Save this search", and for
  writers "Change the selected items" and "Delete the selected items".
- The query is kept in the address of the page, so a search can be
  bookmarked or sent to a colleague. A query too long for an address shows
  "Save this search to share it".
- The search box of the item list gets a choice "Name" (as today) or
  "Everywhere" (the `text` search). The list page itself stays on
  `GET /cis`.

---

## 3. The other items, on the same engine

### 3.0 The module `reporting`

A new module: package `cairn.reporting`, schema `reporting`, its own
`api.py`, `store.py` and `jobs.py`. It calls the engine only through the
functions that `cmdb` publishes (section 2.3). Tables:

| Table | Holds | Tenancy |
|---|---|---|
| `saved_query` | A named query | By owner and visibility (3.2). |
| `favourite` | A person's stars on saved searches and dashboards | The person's own. |
| `quality_rule` | A data quality rule | Global: every role reads the rules. |
| `quality_finding` | One row per item that breaks a rule | Policy on the organization of the item. |
| `quality_daily` | Counts per day, rule and organization | Policy on the organization. |
| `quality_run` | One run of the rules | Global. Counts only. |
| `dashboard` | A named set of widgets | By owner and visibility. |
| `history` | Versions of rules, shared searches and shared dashboards | As the row it is about. |

Every table has row level security, a policy for `cairn_scoped` and a
grant (rule 13). The test file of the module holds the policy checks and
the leak checks, as `vuln` does.

Bulk changes, copy, templates and the delete preview change items, so they
belong to the module `cmdb`.

### 3.1 Export to CSV and Excel (6.2)

**What is exported:** the rows of a query, with its columns and sort order.
The same statement as the search, without paging.

| Endpoint | Use |
|---|---|
| `POST /exports/cis?format=csv` or `xlsx` | Body: a query. The "Export" button of the search screen. |
| `GET /saved-queries/{code}/export?format=csv` | Export by URL: a script or Excel fetches a saved search. |

**How it runs.** One statement (`cmdb.search_rows`) returns rows. Python
reads them from the cursor in blocks and writes the file to the response as
it goes. Memory stays small. This is a stated exception to "one JSON
result" (rule 4): one statement, many rows, each row one JSON array of
cells. A test checks the columns. `Session` gets a `stream` method with the
same span, metric and log as `fetch`.

**Limits.** 100,000 rows per export, 60 seconds, 2 exports at a time per
API process (a third waits or gets 429). At the size of the estate this
covers a full export of every class. So phase 6 has **no export job and no
stored file**: a job would need a place to keep files (a table of large
values or a shared volume) and a clean-up. Scheduled exports sent by email
belong to phase 7 (question 6).

**CSV details.**

- UTF-8 with a byte order mark, so Excel reads accents. Lines end in CRLF.
- `separator=comma` (default) or `semicolon` (Excel in French).
- `headers=codes` (default) gives the column names of the CSV import:
  `class`, `name`, `lifecycle`, `organization` (the path, `Group/Retail`),
  `criticality`, `product_model`, `os`, attribute codes,
  `identifier:<kind>`. So an export can be edited and imported again.
  `headers=labels` gives the labels people read.
- A text cell that starts with `=`, `+`, `-` or `@` gets a leading `'`, so
  a spreadsheet does not run it as a formula. `raw=true` turns this off for
  scripts (question 7).
- Dates are ISO 8601, in UTC.

**Columns.** Any field of section 2.4, plus `contact:<role>` (the names,
joined by a semicolon and a space) and `rel:<type>:<direction>` (the names of the linked
items, at most 20, then "and N more").

**Rights and tenancy.** Any role that reads may export what it reads. The
statement runs as the caller. An export is a POST or a logged GET: the log
of API calls keeps who exported and when (not the content). Contact names
are personal data: they come through the policies of `party`.

**By URL.** The caller sends a bearer token, as for every API call: a
person's token or a machine client (roadmap 1.1). There are no links with
a secret inside the address (question 5).

**Screen.** An "Export" button on the search screen and on the page of a
saved search, with a small panel: format, separator, headers. The browser
downloads the file with the user's token.

### 3.2 Saved searches and favourites (6.3)

`reporting.saved_query`:

| Column | Meaning |
|---|---|
| `code` | A short name for addresses, made by the server from the name (`linux-servers`, then `linux-servers-2` when taken). Unique. Never changes. |
| `name`, `description` | For people. |
| `query` | The query JSON, checked by `cmdb.filter_check` on save. |
| `owner` | The Keycloak subject of the person (the actor name when sign-in is off). |
| `visibility` | `private`, `organization` or `everyone`. |
| `org_id` | For `organization`: shared with those who read this organization. |
| `row_version`, `created_at`, `updated_at`, `updated_by` | |

`reporting.favourite`: owner, kind (`query` or `dashboard`), code,
position.

**A saved search is a definition, not data.** Running it always computes
the result as the caller. Two people who open the same shared search see
different rows, each their own scope. Sharing a search can reveal only its
name and the values typed in its filter.

| Endpoint | Use |
|---|---|
| `GET /saved-queries` | Mine, and those shared with me. `favourites=true` for the stars. |
| `POST /saved-queries` | Save. |
| `GET`, `PATCH`, `DELETE /saved-queries/{code}` | One search. Only the owner (or an administrator) changes or deletes it. |
| `GET /saved-queries/{code}/items` | Run it: a page of results, with `limit` and `offset`. One statement reads the search and runs it. |
| `GET /saved-queries/{code}/export` | Section 3.1. |
| `PUT`, `DELETE /saved-queries/{code}/favourite` | Add or remove my star. |

**Rights** (question 4):

- Any signed-in person saves private searches and sets favourites, also
  the read-only roles. These rows are the person's own settings, not CMDB
  data. Triggers on the tables check the owner.
- Sharing with an organization needs a role that may write and a write
  grant on that organization. Sharing with everyone needs an administrator.
- A search that someone else shared is read-only; "Save a copy" makes a
  private one.

**History.** Each write opens a change set (rule 11), so who and when is
known. Shared searches keep versions in `reporting.history`. Private ones
keep only `updated_at`.

**When the model changes.** A search that names a deleted attribute gives
a clear error when run, and the list marks it "needs a fix".

**Screens.**

- "Saved searches" (lazy page): a table with name, class, owner, shared
  with, a star. Opening one shows its results with "Edit the filter",
  "Export" and the address for export by URL.
- On the search screen: "Save this search" (name, description, who sees
  it).
- The favourites appear as a short list under the search box of the item
  list ("My searches"), loaded after the list itself.

### 3.3 Data quality rules (6.4)

A rule answers: which items of this kind are wrong?

`reporting.quality_rule`:

| Column | Meaning |
|---|---|
| `code`, `name`, `description` | The description says how to fix the item. |
| `category` | Free text for grouping: ownership, lifecycle, model, sources. |
| `scope` | A query: the items the rule checks ("active applications"). |
| `test` | A filter, applied inside the scope. |
| `test_finds` | `errors` (items that match are wrong) or `valid` (items that do not match are wrong). |
| `severity` | `low`, `medium` or `high`. Only for sorting. |
| `enabled`, `state` | State is `ok` or `broken` with a message when the rule no longer compiles. |

Rules seeded as examples (question 9): an active application with no owner
contact; a critical business service with no support team; an active host
with no location; an active item past the end of support; an item of a
source not seen for 30 days; a virtual machine that runs on no host.

**Results.**

- `quality_finding` (rule, item, `org_id`, `since`, last run): one row
  while the item breaks the rule. When the item is right again, the row is
  deleted. `since` tells how long it has been wrong.
- `quality_daily` (day, rule, `org_id`, checked, errors): the counts after
  each nightly run, for the trend and for dashboards.
- `quality_run`: start, end, state, number of rules, of errors, of broken
  rules.

**The run.** A job kind `reporting.quality_run`, with a schedule every
night and "Run now". For each enabled rule the handler runs one set-based
statement: build the statement of the rule with the engine, then insert
the new findings, delete the ones that are fixed, and count. A rule that
fails (deleted attribute, time limit of 60 seconds) is marked `broken`;
the others go on. The job is safe to run twice.

**Whose view?** The worker runs as the owner of the tables and sees every
organization. So a finding is true for the whole CMDB: "this application
has no instance" is not a side effect of what one caller may see. Each
finding carries the organization of its item; the policy and a join to
`cmdb.ci` as the caller filter the reads. No definer function is needed.

One consequence to accept: a rule with a link test can tell the owner of
an item something about a linked item of another unit ("a critical service
depends on your server"). Only administrators write rules, and a finding
only says "item X breaks rule R". ADR 0054 records this.

| Endpoint | Use |
|---|---|
| `GET /quality-rules`, `POST /quality-rules` | List (with counts: checked, errors, percent) and create. |
| `GET`, `PATCH`, `DELETE /quality-rules/{code}` | One rule. |
| `GET /quality-rules/{code}/items` | The error list of a rule: items with `since`, with filters `organization` and page. |
| `GET /quality-rules/{code}/export` | The error list as CSV or Excel. |
| `POST /quality-rules/run` | Run now (administrators). Adds a job. |
| `GET /quality/summary` | Counts per rule, and per organization with `group=organization`; the trend with `days=`. |
| `GET /quality/runs` | The last runs. |
| `GET /cis/{ci_id}/quality` | The rules this item breaks. |

**Rights.** Administrators create and change rules. Every role reads the
rules. Findings and counts follow the read scope. Each change of a rule is
a version in `reporting.history` with its change set.

**Screens.**

- "Data quality" (lazy page): a table of rules grouped by category: name,
  items checked, errors, percent, a small trend of 30 days, date of the
  last run. A filter by organization. The percent is plain text; no colour
  unless a rule is broken (that needs action).
- The page of a rule: what it checks, how to fix, the error list (name,
  class, organization, wrong since) with "Export", and for administrators
  "Edit" and "Run now". The rule editor reuses the condition builder of
  the search screen, with a live count ("12 of 340 items would be
  errors") computed as the caller through the search endpoint.
- The item page gets a short section "Data quality" listing the rules the
  item breaks. It is loaded on first use, and shown only when there is at
  least one.

### 3.4 Dashboards (6.6)

`reporting.dashboard`: `code`, `name`, `description`, `owner`,
`visibility` and `org_id` (same meaning as for saved searches), and
`widgets`: a JSON list of at most 12 widgets, checked on save.

Widget kinds:

| Kind | Shows | Defined by |
|---|---|---|
| `count` | One number, with a link to the list behind it | A query, or the code of a saved search |
| `groups` | Counts per value of one field, as bars with their numbers | A query and `group_by`; `top` (default 10), the rest is "Other" |
| `list` | The first rows of a query | A query with columns and sort; at most 20 rows |
| `quality` | Errors per rule, or the trend of the errors | Rule codes or a category; `days` |

`group_by` takes any field of type list value, yes or no, reference or
class, and a date field by month. **The owner organization is a group
field**: "items by organization", with the names read through
`party.organization_info` as the caller.

**How it runs.** `GET /dashboards/{code}/data` is one statement: a function
of `reporting` reads the dashboard, and for each widget calls
`cmdb.search_groups`, `search_json` or its own counts of findings. It runs
as the caller, so two people see different numbers on the same dashboard,
each their own scope. A widget that fails returns its error text; the
others still show. No cache in phase 6: a cache is the classic place for a
leak between units, and the counts take milliseconds at this size.

| Endpoint | Use |
|---|---|
| `GET /dashboards`, `POST /dashboards` | List and create. |
| `GET`, `PATCH`, `DELETE /dashboards/{code}` | The definition. |
| `GET /dashboards/{code}/data` | The numbers of all widgets. |
| `POST /dashboards/preview` | The numbers of one widget that is not saved yet, for the editor. |
| `PUT`, `DELETE /dashboards/{code}/favourite` | My star. |

**Rights.** As for saved searches: private for everybody, shared with an
organization by a writer of it, shared with everyone by an administrator.
One seeded dashboard "Overview": items by class, by lifecycle, by
organization, by criticality, by end-of-support status, and data quality
errors by rule.

**Screens.**

- "Dashboards" (lazy page): the list, then one dashboard as a grid of
  two columns. Each widget has a title, its number or bars or rows, and a
  link "See the items". Bars are horizontal, one colour, with the number
  at the end of each bar and a table view for screen readers. No pie
  charts, no animation, no chart library.
- "Edit": add, remove and move widgets; a widget form picks a kind, a
  saved search or "define here" (the condition builder), and the group
  field.
- The first page of Cairn stays the item list. A favourite dashboard is one
  click away in the menu.

### 3.5 Past state

See section 5.

### 3.6 Bulk modify and delete, copy, templates, delete preview (6.7)

**Which items.** A bulk call names its items in one of two ways: a list of
ids (the ticked rows, at most 2,000), or a query ("all 1,340 results")
with `expected_count`. If the count differs when the call applies, nothing
is written and the answer is 409: the set changed since the preview.

| Endpoint | Use |
|---|---|
| `GET /cis/{ci_id}/delete-preview` | What deleting this item will do. |
| `POST /bulk/cis/delete?apply=` | Preview (without `apply`) or delete many items. |
| `POST /bulk/cis/update?apply=` | Preview or change many items. |
| `POST /cis/{ci_id}/copy` | Make a copy. |
| `GET /templates`, `POST /templates`, `GET`, `PATCH`, `DELETE /templates/{code}` | Templates. |

`apply` works as in the CSV import: without it, nothing is written and the
answer says what would happen.

**Delete preview.** For one item or a set, the answer lists:

- the relationships that will be deleted with it (the cascade of migration
  0004), by type, with the names of the other ends the caller may read and
  a count of the hidden ones;
- what depends on it: the number of impacted items and their highest
  criticality, from the impact walk that exists;
- what else goes away with it: contacts, identifiers, software lists,
  open exposures, linked records, each as a count;
- what blocks the delete: no right on the class, outside the write scope;
- a reminder that the item can be restored from "Deleted items".

Each module gives its own count through a function it publishes, as
`party` and `cmdb` do today for the owner checks.

**Bulk delete.** One statement soft-deletes the items, in one change set.
A reason is required. The triggers check the right `delete` and the write
scope for every row; one refusal cancels all. The preview finds the
refusals first and names them.

**Bulk modify.** The fields: lifecycle, organization, criticality, product
model, operating system, and the attributes of the chosen class. A value
of `null` empties an attribute. One statement updates the items; the
triggers that exist check the rights, the write scope, the attribute
types, the lifecycle transitions and the uniqueness rules, write one
version per item and the claims of an edit by hand (ADR 0030). All or
nothing. A reason is required, so the history of each item says why.

The preview returns: the number of items, old and new value for the first
50, and the items that would be refused with the reason (no right, outside
the write scope, transition not allowed, field managed by a source). It
also warns: "this change locks the field against the sources on N items",
because an edit by hand is a lock.

Not in phase 6: adding a contact or a relationship to many items at once
(question 13). The CSV import already does relationships in bulk.

**Copy.** `POST /cis/{ci_id}/copy` with a new name, and choices: the
organization, "also copy contacts" and "also copy relationships" (by
type). One statement creates the item with the same class, attributes,
criticality and models, lifecycle `planned`, then the chosen links. Not
copied: identifiers (they must be unique), claims, software lists,
exposures, history, linked records. The triggers check everything as for a
normal create. The reason of the change set says "Copy of X". The screen
then opens the edit form of the copy.

**Templates.** Table `cmdb.ci_template`: `code`, `name`, `description`,
class, `org_id` (empty: for all organizations), and `values` (lifecycle,
criticality, models, attributes). The values are checked against the
attribute definitions on save; required attributes may be missing. A
template is not an item: it is in no list, no report and no uniqueness
rule. Using one is a screen matter: "New item" offers "Start from a
template" for the chosen class and fills the form; the create call is the
normal `POST /cis`. Administrators manage templates for all; a writer of
an organization manages those of that organization (question 14). Changes
keep versions in a small history table with the change set.

**Screens.**

- The search screen and the item list get a tick box per row for writers,
  and the actions "Change" and "Delete". Each opens a lazy page with three
  steps: choose (fields and values, or nothing for delete), preview, and
  confirm with the reason. The confirm button names the action and the
  count ("Delete 37 items").
- Deleting one item from its page shows the same preview first.
- The item page gets "Copy" and, for those who may, "Save as template".
- "Templates" is a lazy page under the administration menu.

---

## 4. Excel export: a new dependency or our own writer?

| Option | Licence | For | Against |
|---|---|---|---|
| **Our own minimal writer** (chosen) | Ours | No dependency (ADR 0004 prefers this when we need little). About 150 lines with `zipfile`. We need one sheet of text, numbers and dates only. | We own the format details. No test can open the file in real Excel in CI. |
| XlsxWriter | BSD-2-Clause | Pure Python, no dependency of its own, write only, well kept. Formats, charts, many sheets. | A dependency for features we do not need now. |
| openpyxl | MIT | Reads and writes. | Brings `et_xmlfile`. Reading is not needed. Slower and larger in memory. |
| CSV only | | Nothing to build. | Excel guesses types: host names become dates, long numbers lose digits, leading zeros vanish. The roadmap asks for Excel. |

**What the writer produces.** An `.xlsx` file is a zip of XML files. The
smallest valid workbook has six parts: `[Content_Types].xml`,
`_rels/.rels`, `xl/workbook.xml`, `xl/_rels/workbook.xml.rels`,
`xl/styles.xml` and `xl/worksheets/sheet1.xml`. Choices:

- Text cells are **inline strings**, so no shared strings table is needed
  and the sheet can be written row by row.
- A text cell is never a formula in this format, so there is no formula
  risk and no leading `'`.
- Numbers are number cells. Dates and times are stored as Excel day
  numbers with a date format from the styles part. Times are UTC, and the
  header says so.
- The header row is bold and frozen; the sheet has a filter on the header.
- Text is escaped for XML, and characters that XML 1.0 forbids are
  removed. A cell is cut at Excel's limit of 32,767 characters.
- The export limit of 100,000 rows is far under Excel's 1,048,576.

**Tests.** The test opens the zip with the standard library, parses the
XML and checks cells, types and escaping (also hostile text). The pull
request records one manual check in Excel and in LibreOffice. If the owner
later wants formats, several sheets or charts in the file, switch to
XlsxWriter with an entry in `docs/dependencies.md`: its licence is
permissive, so it needs no special approval (question 8).

The UI needs no library: the server builds the file.

---

## 5. The state of the CMDB at a past date (6.5)

### 5.1 How it is built

Every change of an item writes a row in `cmdb.ci_history` with the full
row as `snapshot`, and the period `valid_from` to `valid_to` in which that
version was the current one. So:

> the items at time T are the versions whose period holds T and whose
> snapshot is not deleted.

The same holds for relationships with `cmdb.ci_rel_history`. Identifiers
have versions with a time in `cmdb.ci_identifier_history`: the state at T
is the last version of each identifier before T that is not a removal.

**One new index per history table.** Today the history has a BRIN index on
`valid_from` and the primary key. "Period holds T" needs both ends, so the
migration adds a GiST index on the range (`valid_from`, `valid_to`) of
`ci_history` and of `ci_rel_history`. Range types are built in: no
extension.

**The engine works on the past unchanged.** A snapshot is turned back into
a row of the type `cmdb.ci` (`jsonb_populate_record`). The engine builds
its conditions for the alias `c` and its columns; with `at`, `c` is "the
versions valid at T" and not the table. Link tests read
`ci_rel_history` in the same way. So filters, sorting, columns, export and
counts all work as of a date with one code path.

**Tenancy is already right.** The policies of migration 0016 show a
version only when the item belonged to an organization of the caller *when
the version was written*. A scoped caller sees the past of their own
units, and not the past of an item that was moved in from another unit.

### 5.2 API and screens

| Endpoint | Use |
|---|---|
| `GET /cis/{ci_id}/state?at=` | The item as it was: fields, attributes, relationships with the names at that time, identifiers. 404 when the item did not exist then, or the caller could not read it then. |
| `POST /search/cis` with `"at"` in the query | The list as of a date. |
| `POST /exports/cis` with `"at"` | The export as of a date. |

- The search screen gets a field "As of" (date and time, empty means now).
  When it is set, a line above the results says "The CMDB as it was on
  1 June 2026 at 00:00" with "Back to today". Bulk actions are hidden.
- Clicking an item in such a list opens the lazy page "Item at a date":
  the same layout as the item page, read only, with the same line and a
  link "See this item today". The history section of the item page gets a
  link "See the item at this date" on each version.

### 5.3 Cost

- A list as of T reads the versions valid at T through the new index: as
  many rows as there were items then. The filter then runs on JSON
  snapshots with no attribute or text index. Expected on 100,000 items:
  under one second for column filters, a few seconds with link tests. The
  time limit is 30 seconds. To be measured in the step, on the large seed
  with generated history (10 versions per item).
- One item as of T is two index reads.
- Writes get slower by one index entry per version (and one update when a
  version closes). The step measures it with the bulk test of
  `tests/test_recon_claims_scale.py` as the base line.
- Storage: no new data. The index is small next to the snapshots.

### 5.4 Limits

- **Only what the history holds.** Items, their attributes, relationships
  and identifiers. Not as of a date in phase 6: contacts (their history is
  in the module `party`; it can publish a function later), software lists
  and exposures (the module `vuln` keeps its own periods), claims and
  linked records.
- **Names of today.** Organizations, product models, lookup values and
  class labels are shown with their current names.
- **The model of today.** A filter is checked against the current
  metamodel. An attribute that was deleted since is still shown on the
  item as it was, by its code, but cannot be used in a filter.
- **`last_seen_at` is not exact.** A heartbeat writes no version (data
  model principle 7), so this field is not offered as of a date.
- **No impact or graph as of a date.** The walks read the live tables.
- **Text search scans.** The trigram index covers only live items.
- **Old versions.** Versions written before migration 0014 have no owner
  of their own; migration 0016 gave them the current owner.
- **Before the first load** there is nothing. History is never deleted, so
  every date after it works.

A list of "what changed between two dates" is a natural next view on the
same index. It is not in the roadmap item (question 15).

---

## 6. Steps (one intent per pull request)

Each step has its back end, OpenAPI, screens where named, integration
tests and end-to-end tests. Tests are new files. UI pages are lazy
(`loadComponent`), and each step checks the size of the first download.
Migration and ADR numbers below are the planned ones; steps built in
parallel take the next free number when they merge.

### Step 1 — The engine: fields, groups, sort and paging (6.1, part 1)

- Migration 0056: `cmdb.filter_fields`, `filter_check`, `filter_where`,
  `filter_sql`, `search_json`. ADR 0052 "One filter engine, compiled in the
  database". The time limit in the set-up statement of the session.
- API: `POST /search/cis`, `POST /search/check`,
  `GET /classes/{code}/filter-fields`, `GET /search/sql`. The log of API
  calls skips the two search POSTs. No screen.

Needs: nothing. Acceptance:

- Every field and operator of section 2.4 has a test with a right and a
  wrong value. An unknown field, a wrong type or a too large query gives
  422 with a plain message.
- The hostile test set of section 2.8 passes.
- A scoped caller never gets an item, a total or a sort position of
  another unit.
- Plans on the large seed are in the pull request; a page stays under the
  time limit of the test, as the owner and as a scoped caller.

### Step 2 — Links, contacts and identifiers in filters (6.1, part 2)

- Migration 0057: link tests with `where`, `link` and `count`; contact
  tests; `identifier:<kind>`.

Needs: step 1. Acceptance:

- "Servers that run an application owned by team X" returns the right
  servers on the demo estate.
- "Applications with no instance" works with `not`.
- A link towards an item of another unit does not match for a scoped
  caller, and nothing about that item is in the answer.

### Step 3 — Search inside attributes (6.1, part 3)

- Migration 0058: `cmdb.ci_search_text`, the two trigram indexes, the
  `text` key of a query.
- The search box of the item list gets "Name / Everywhere".

Needs: step 1. Acceptance: a part of an attribute value, of an IP address
and of a serial number finds the item; the plan uses the index; writing
2,000 items is not slower than the stated margin.

### Step 4 — The search screen (6.1, part 4)

- Lazy page `/search`: class, text, condition lines, groups, linked items,
  the sentence, columns, sort, the query in the address.

Needs: steps 1 and 2 (3 for the text box). Acceptance: a person builds the
example of section 2.1 without typing JSON; the page reloads to the same
search from its address; the first download stays at or under 450 kB.

### Step 5 — Export to CSV and Excel (6.2)

- `cmdb.search_rows`; `Session.stream`; the CSV writer and the xlsx
  writer; `POST /exports/cis`; the "Export" panel.

Needs: step 1. Acceptance:

- A CSV export with code headers imports again with no change
  ("unchanged" for every row).
- The xlsx parts are valid XML; text that looks like a formula or holds
  control characters is safe; dates are date cells.
- 100,000 rows export within the time limit with flat memory.
- An export holds only rows the caller may read, and is in the log of API
  calls.

### Step 6 — Saved searches and favourites (6.3)

- Migration 0059: schema `reporting`, `saved_query`, `favourite`,
  `history`, policies. ADR 0053 "The reporting module: saved searches are
  definitions, results follow the caller".
- API of section 3.2, with `GET /saved-queries/{code}/export`. Screens:
  "Saved searches", "Save this search", "My searches".

Needs: step 1; step 5 for the export by URL. Acceptance:

- A read-only role saves a private search and a favourite; it cannot
  share.
- A shared search gives each caller their own rows.
- A machine client fetches an export by URL with its token.
- A search that names a deleted attribute shows "needs a fix".

### Step 7 — Data quality rules and the run (6.4, part 1)

- Migration 0060: `quality_rule`, `quality_finding`, `quality_daily`,
  `quality_run`, policies, seeded rules; job kind
  `reporting.quality_run` and its schedule. ADR 0054 "Data quality rules
  run on the whole CMDB, results belong to the item's organization".
- API: rules, run now, summary, runs.

Needs: step 2. Acceptance:

- A run adds findings, removes fixed ones and keeps `since`.
- A second run with no change writes nothing but the daily counts.
- A broken rule is marked and does not stop the run.
- Unit A sees no finding and no count of unit B.

### Step 8 — Data quality screens (6.4, part 2)

- `GET /quality-rules/{code}/items` and `/export`,
  `GET /cis/{ci_id}/quality`. Screens: "Data quality", the page of a rule,
  the rule editor, the section on the item page.

Needs: steps 7 and 4 (the condition builder); step 5 for the export.

### Step 9 — An item at a past date (6.5, part 1)

- Migration 0061: the two range indexes; `cmdb.ci_state_at`. ADR 0055
  "Past state is read from history".
- API: `GET /cis/{ci_id}/state`. Screen: "Item at a date" and the links
  from the history section.

Needs: nothing. Acceptance:

- After three changes and a delete, each date gives the right version,
  relationships and identifiers; a date before the item gives 404.
- A scoped caller does not see the item at a date when it belonged to
  another unit.
- The cost of the indexes on writes is measured and in the pull request.

### Step 10 — Search and export at a past date (6.5, part 2)

- Migration 0062: the `at` key in the engine. The "As of" field of the
  search screen.

Needs: steps 1, 2, 4 and 9; step 5 for the export. Acceptance: the count of
a class as of last month equals the count taken then; a link test as of a
date uses the relationships of that date.

### Step 11 — Dashboards: data and view (6.6, part 1)

- Migration 0063: `dashboard`, `cmdb.search_groups`, the seeded
  "Overview". API: list, read, data. Screen: "Dashboards" (view only).

Needs: step 1; step 7 for the `quality` widget (it can join in step 12).
Acceptance:

- Group counts add up to the count of the same query.
- Grouping by organization gives a scoped caller only their
  organizations, and the totals are their own.
- One failing widget does not hide the others.

### Step 12 — Dashboards: the editor (6.6, part 2)

- API: create, change, delete, preview, favourite. Screen: "Edit".

Needs: steps 11, 6 and 4.

### Step 13 — Delete preview and bulk delete (6.7, part 1)

- Migration 0064: `cmdb.delete_preview`, `cmdb.bulk_delete`, the counts
  that `party`, `recon` and `vuln` publish. API and the three-step page.
  The single delete of the item page shows the preview.

Needs: nothing for ids; step 1 for "all results".

### Step 14 — Bulk modify (6.7, part 2)

- Migration 0065: `cmdb.bulk_update`. API and the page.

Needs: step 13 (the shared page and selection); step 1 for "all results".
Acceptance for 13 and 14:

- The preview writes nothing. Apply writes all or nothing, in one change
  set with the reason.
- A row the caller may not change cancels the whole call, and the preview
  names it.
- A changed set between preview and apply gives 409.
- A field managed by a source is refused; the lock warning shows.

### Step 15 — Copy an item (6.7, part 3)

- Migration 0066: `cmdb.copy_ci`, `party.copy_ci_contacts`. API and the
  "Copy" action.

Needs: nothing.

### Step 16 — Templates (6.7, part 4)

- Migration 0067: `cmdb.ci_template` and its history. API, the
  "Templates" page, "Start from a template", "Save as template".

Needs: nothing.

### What can run in parallel

| Track | Steps, in order | Waits for |
|---|---|---|
| Engine | 1 | nothing |
| Search | 2, 3 (side by side), then 4 | 1 |
| Output | 5, then 6 | 1 |
| Data quality | 7, then 8 | 2 for step 7; 4 for step 8 |
| Dashboards | 11, then 12 | 1 for step 11; 4 and 6 for step 12 |
| Past state | 9, then 10 | nothing for step 9; 1, 2 and 4 for step 10 |
| Bulk changes | 13, then 14 | nothing (1 for "all results") |
| Copy | 15 | nothing |
| Templates | 16 | nothing |

- Step 1 is the base of every track that uses the engine. It has no
  screen, so it can be reviewed alone.
- After step 1, the tracks Search, Output and Dashboards run side by
  side.
- Steps 9, 13, 15 and 16 need nothing from the engine. They can start on
  day one, next to step 1.
- Two steps that both add a migration must not merge at the same time
  with the same number; the second takes the next one.

---

## 7. Risks and questions

### Main risks of the phase

| Risk | What we do |
|---|---|
| SQL injection through the engine, the first dynamic SQL in a request | The five rules of section 2.8, the hostile test set, functions that run as the caller and never write, an ADR, and a review of the engine alone (step 1 has no screen). |
| A read leak through a search, a count, a sort order, an export, a dashboard or a finding | No definer function. Every statement runs as the caller, or stores the organization with a policy. Leak tests for every new endpoint, also the POSTs that the leak suite does not see. No cache. |
| A slow query holds a connection | Shape limits, a time limit per kind of call, page and row limits, 2 exports at a time, plan checks on the large seed. |
| The engine grows into a query language | The format has a version. New operators need a reason and a test set. No free SQL, no functions in filters. |
| Stored queries break when the model changes | A clear error, a "needs a fix" mark, a `broken` state for rules. The run goes on. |
| The xlsx file does not open in some Excel version | A small fixed set of parts, a manual check in the pull request, and XlsxWriter as the way out. |
| CSV round trip changes data | A test exports and imports the demo estate and expects "unchanged". The leading `'` is only added to text that looks like a formula, and `raw=true` removes it. |
| Bulk change by mistake | Preview first, the count in the button, a required reason, all or nothing, 2,000 items per call, one change set that shows what to undo, soft delete with restore. |
| A bulk change locks fields against the sources | The preview says how many items get the lock. Fields managed by a source are refused. |
| Past state is read as complete when it is not | The screen names what is not as of a date (contacts, software, names of today). |
| The range indexes slow down every write | Measured in step 9 before merge. If the cost is high, the index of relationships can be left out and item pages still work. |
| A finding tells a unit something about another unit's item | Only administrators write rules. A finding names only the caller's own item. Recorded in ADR 0054. |
| The first download grows | Every screen is lazy. The list and item pages get links and one small choice only. The bundle test runs in each step. |
| 16 pull requests | Steps 1 to 5 give search and export. The four tracks are independent after step 1. |

### Questions for the owner

1. **Is the engine compiled in the database?**
   Recommended: yes (section 2.2), with ADR 0052. It is the only way to
   run a stored query in one statement. It adds dynamic SQL inside
   functions, under the five rules of section 2.8. The other choice is
   Python with `psycopg.sql` and an exception to "one request, one
   statement" for every stored query.

2. **Does `GET /cis` stay as it is?**
   Recommended: yes. Its tests and its plan checks stay valid. The new
   endpoint is `POST /search/cis`. Moving the list page onto the engine
   can come later, when the engine has proved itself.

3. **Is a search by POST left out of the log of API calls?**
   Recommended: yes for `POST /search/cis` and `POST /search/check` (they
   read). Exports stay in the log: who exported, when, which saved search.

4. **May read-only roles (RSSI, risk manager, IT manager) save things?**
   Recommended: yes, their own private searches, favourites and
   dashboards. These are personal settings, not CMDB data. Sharing with an
   organization needs a writer of that organization; sharing with everyone
   needs an administrator.

5. **Export by URL: with a token, or with a secret link?**
   Recommended: with a bearer token only (a person or a machine client).
   A link with a secret in the address ends up in logs and mails, and it
   would need its own rights model.

6. **Big or scheduled exports as jobs?**
   Recommended: not in phase 6. Streaming covers 100,000 rows. Scheduled
   exports sent to people fit phase 7 (notifications), together with the
   decision where files are kept.

7. **Formula protection in CSV?**
   Recommended: on by default (a leading `'` on text cells that start with
   `=`, `+`, `-` or `@`), off with `raw=true`. The Excel export does not
   need it.

8. **Our own xlsx writer, or XlsxWriter?**
   Recommended: our own, about 150 lines, one sheet. Switch to XlsxWriter
   (BSD-2-Clause, no dependencies) only if formats, several sheets or
   charts in the file are wanted.

9. **Which data quality rules come seeded, and are they on?**
   Recommended: the six of section 3.3, turned on, at severity medium. An
   administrator turns off or changes any of them. The screen says "Data
   quality", because "audit" already means the log of API calls.

10. **Fields from other modules in filters (vulnerabilities, sources)?**
    Recommended: not in phase 6. The engine keeps the place for them. The
    first candidates after it: "has an open vulnerability" and "has a
    record of source X".

11. **Link tests "at any depth"?**
    Recommended: no. Three nested levels cover the questions of the
    personas. "Everything that depends on X" stays the impact view.

12. **Indexes per attribute (`attr_def.is_indexed`)?**
    Recommended: not now. The flag creates nothing today, and a filter on
    one class is fast at 100,000 items. A plan check can ask for one.

13. **Bulk add of a contact or a relationship?**
    Recommended: after phase 6, as one small step ("set the owner team on
    these 40 applications"). The CSV import covers relationships today.

14. **Who manages templates?**
    Recommended: administrators for templates of all organizations; a
    person with a write grant for the templates of their organization.

15. **"What changed between two dates"?**
    Recommended: not in phase 6. It is a cheap next view on the same index.

16. **Is "global search" items only?**
    Recommended: yes in phase 6. People, teams and organizations keep
    their own search boxes. One box over all of them can come with the
    menu work of phase 7.

17. **How long are daily quality counts kept?**
    Recommended: for ever. One row per day, rule and organization is
    small.
