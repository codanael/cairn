# ADR 0052: One filter engine, compiled in the database

- Status: proposed
- Date: 2026-12-11

## Context

Roadmap item 6.1, step 1 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 2 and 6). People
need to find items with any condition on any field: "active servers whose
OS family is Linux and whose support ends within 90 days". Later steps of
the phase store such conditions (saved searches, data quality rules,
dashboard widgets) and run them. `GET /cis` has seven fixed filters; it
stays as it is.

Our rules ask for one SQL statement per request (data access rule 2), values
always as parameters (rule 5) and every read as the caller (rule 13). A
stored query must be read and run by the same statement. No function called
by a request built SQL text before this step.

## Decision

### Where the query is compiled

The query is a JSON document. PL/pgSQL functions in the schema `cmdb`
(migration 0056) check it against the metamodel tables and build one SQL
statement; `cmdb.search_json` runs it with `execute ... using`. Python only
checks the shape and the size with a Pydantic model (`cairn.cmdb.query`),
then sends the whole query as one parameter. So a bad query is refused twice.

Why the database (design section 2.2, option A):

- One statement per request also for a stored query: only the database can
  read a saved search and run it in the same statement.
- The checks against `attr_def` and the search see the same data in the same
  snapshot. No cache of the metamodel in the API process.
- One engine for requests, the worker and `psql`.

Options not taken: Python with `psycopg.sql` (one or two more statements per
request to read the metamodel and a stored query) and one function that
tests every row against the JSON (no index, too slow at 100,000 items).

### The JSON format (version 1)

| Key | Meaning |
|---|---|
| `v` | The version of the format: `1`. Optional. |
| `class` | A class code; its subclasses are included. Optional. |
| `where` | A field test, or a group: `{"and": [...]}`, `{"or": [...]}`, `{"not": {...}}`. |
| `columns` | Up to 30 fields to return, in order. Default: name, class, lifecycle, organization, criticality, eol_status. |
| `sort` | Up to 3 keys `{"field": ..., "dir": "asc" or "desc"}`. Default: name. Empty values last, then the id. |
| `include_obsolete` | Also Retired and Disposed items (ADR 0027). Default false. |

A field test is `{"field": "attr:os_family", "op": "in", "value":
["linux"]}`. The fields are the item fields `id`, `name`, `class`,
`lifecycle`, `organization` (with `"subtree": true` for the organizations
below), `criticality`, `product_model`, `os_model`, `end_of_support`,
`eol_status`, `created_at`, `updated_at`, `last_seen_at`, and
`attr:<code>`. Each kind of field has its operators (design section 2.4);
`GET /classes/{code}/filter-fields` lists them for a class.

The API: `POST /search/cis` (a page and the total), `POST /search/check`
(the errors in words), `GET /classes/{code}/filter-fields`, and
`GET /search/sql` (the statement, administrators only, for plan checks).

### Safe from SQL injection

1. **Values stay in the parameter.** The statement reads each value from
   its first parameter, the whole query, by a path:
   `$1 #> '{where,and,0,value}'`. A path holds only fixed key names and
   positions that the engine counts. The page size and the offset are the
   parameters `$2` and `$3` (integers).
2. **Names come from the metamodel.** An item field is one of a fixed list.
   An attribute code is read from `cmdb.attr_def` and the code read there is
   written with `format('%L')`. The class of the query is written as the ids
   of its subtree, read from `cmdb.ci_class`. A name that is not in the
   tables is an error before any text is built.
3. **Everything else is a constant.** Operators, sort directions and group
   words are chosen with `case` from fixed lists.
4. **Run as the caller.** Every function is SECURITY INVOKER. The search
   function is STABLE, so PostgreSQL refuses any write in the statement it
   runs.
5. **A hostile test set.** `tests/test_filter_engine.py` sends quotes,
   comment signs, `$1`, long strings and wrong types in every position of
   the format (value, field, operator, class, sort, column, key names,
   nested groups) to the database functions directly. The answer is an
   error with SQLSTATE `CMD01` or a normal result, and the text of
   `cmdb.filter_sql` never holds the input.

A cast of a stored value is guarded (`pg_input_is_valid`, or the JSON type
for numbers and booleans), so a value that does not fit its type (a deleted
item from before a change of type, an item of a class outside the query)
compares as "not set" and never stops the statement.

### Tenancy

The statement runs as the caller: with reading by organization on, as
`cairn_scoped`, so the policies of migration 0016 filter every item, the
total, the sort order and the names in the cells. The engine never checks
that an organization or an item of a value exists: "unknown organization"
would tell a scoped caller that a hidden one exists. A test on an id of
another unit just finds nothing.

### Null and `not`

A test on a field that is not set is null, not false. `not` turns null into
false first, so `{"not": {"field": "attr:os_family", "op": "eq", "value":
"linux"}}` finds the items without an OS family too. `ne` uses
`is distinct from` for the same reason. The tests stay bare elsewhere, so
PostgreSQL can use the indexes (GIN on `attrs`, trigrams on the name).

### Cost guards

- Shape, checked by Pydantic and again by the database: 32 kB of JSON, 50
  conditions (groups count), groups 5 levels deep, 200 values in `in`, 30
  columns, 3 sort keys.
- Page: `limit` 1 to 200, `offset` up to 10,000 ("narrow the search or
  export").
- Time: the set-up statement of the session of a search sets a local
  `statement_timeout` of 10 seconds (`CAIRN_SEARCH_TIMEOUT_MS`). A search
  that runs longer is cancelled: 503 "this search takes too long; add a
  class or a condition".
- JIT is off in `cmdb.search_json`.

### Reads by POST

A search is sent as a body, so it is a POST. The routes are marked
(`READ_ONLY_POST` in `cairn.auth.api`, `x-cairn-read-only` in the OpenAPI
document): every role that reads may call them, and the log of API calls
(ADR 0014) leaves them out unless they are refused. The leak suite calls
only GET operations, so `tests/test_filter_engine.py` runs the leak checks
of these POSTs itself.

### Choices made where the design was open

- `POST /search/check` gives the first error only (a list of one).
- The criticality also takes `lt`, `le`, `gt` and `ge`, compared by rank
  ("compared by rank" in section 2.4). `id` and `class` take `eq` and `in`;
  `not` gives the opposite.
- `organization` takes `eq`, `in` and `is_set`, as a reference.
- The cell of `organization` is `{id, name}`; of `product_model` and
  `os_model` the model as in an item; of an attribute its stored value.
- `cmdb.filter_check` builds the statement and throws it away, so the check
  and the search never disagree.
- The time limit is a setting (default 10 seconds), so a test can lower it.

### Places kept for later steps

Each is refused today with a plain message: link and contact tests (`rel`,
`contact`) and `identifier:<kind>` fields (step 2), the key `text` (step 3),
the key `at` (step 10), and the modes `groups`, `ids` and `rows` of
`cmdb.filter_sql` (steps 5, 11 and 13).

Step 2 fills the first three (migration 0057,
[ADR 0053](0053-links-contacts-and-identifiers-in-filters.md)), under the
same rules.

Step 3 fills the key `text` (migration 0058), under the same rules: the
statement reads each word from `$1` by its position
(`cmdb.filter_text_like($1, 2)`), so the text of the statement holds no
word. The words are found with two trigram indexes, on the immutable
`cmdb.ci_search_text(name, attrs)` and on the value of the identifiers. The
migration explains why that function is honestly IMMUTABLE. A scoped
caller cannot use these indexes (row level security and `LIKE`, see
`docs/data-access.md`): the search reads the items of their organizations,
and every identifier row, which the policy filters one by one.

## Consequences

- Dynamic SQL inside the database is new in Cairn. It is kept to the
  functions `cmdb.filter_*` and `cmdb.search_json`, under the five rules
  above, and every change to them needs the hostile test set to pass.
- A function hides its plan: `cmdb.filter_sql` gives the text, which a
  reviewer explains with `prepare` and `explain execute`
  (`docs/data-access.md`).
- PL/pgSQL is not type-checked like Python; the tests through the API and
  against the functions are the check.
- `pg_input_is_valid` needs PostgreSQL 16 or later.
- A new data type of attribute needs a line in `cmdb.filter_attr_expr` and
  `cmdb.filter_ops`; until then, a filter on it is refused.
