# Data access

Cairn has no ORM. Python talks to PostgreSQL with hand-written SQL through
psycopg 3, and the heavy logic lives in the database. The decision is in
[ADR 0002](adr/0002-tech-stack.md) and
[ADR 0003](adr/0003-modular-monolith-sql-first.md). It was reviewed on
2026-12-03 and kept: after 5 feature pull requests, an ORM would have
prevented 1 of 5 real problems (the missing connection pool).

Read this file before you change SQL, a `store.py` file or a migration.

## How a request reaches the database

1. FastAPI and Pydantic check the shape of the request (`<module>/api.py`).
2. `store.session()` takes a pooled connection and opens one transaction.
   For a write, it first calls `cmdb.begin_change()`, so every version gets
   a change set. For any other request with sign-in on, it first calls
   `rights.set_caller()`. Both resolve the caller's scope and, with reading
   by organization on, switch the transaction to the role `cairn_scoped`, so
   row level security applies ([ADR 0017](adr/0017-tenancy-every-ci-belongs-to-one-organization.md)).
3. `Session.fetch()` runs one SQL statement and records a span, a metric and
   a log line.
4. Database triggers validate the data, bump `row_version` and write history.
   `store.session()` maps database errors to HTTP codes.
5. The statement returns one JSON document. A Pydantic model validates it.

## Rules

1. **No ORM.** No SQLAlchemy ORM, SQLModel, Django ORM, Tortoise or Peewee.
   A query builder (SQLAlchemy Core) needs an ADR and the owner's approval
   first.
2. **One request, one statement.** An endpoint runs one SQL statement
   through `store.session()` and `Session.fetch()`, after the set-up
   statement of the session (rule 11). SQL lives in the
   module's `store.py` as named constants, or in a database function. No SQL
   text in `api.py`.
   The log of API calls ([ADR 0014](adr/0014-log-of-api-calls.md)) is not a
   statement of the request: a background writer stores it after the
   response, in its own transaction.
3. **Logic goes where it fits.** Set-based work, joins, aggregates, graph
   walks and integrity rules go in SQL. Orchestration, connectors and HTTP go
   in Python. Never load rows into Python to filter, join or aggregate them.
4. **One JSON result, one model, one test.** The statement builds its result
   with `jsonb_build_object` / `jsonb_agg`. A Pydantic model validates it.
   Every query has at least one test through the API, against a real
   PostgreSQL, that checks the keys the client uses. The type checker cannot
   see SQL, so this test is the only check that SQL and model agree.
5. **Values are always parameters.** Use named placeholders `%(name)s`. Only
   constant SQL fragments may be put together with f-strings (mark them
   `# noqa: S608` with a reason). When a part of the query depends on input
   (a sort column, many optional filters), compose it with `psycopg.sql`.
   Never format input into SQL.
6. **A changed function or view is written in full.** The migration holds the
   complete new definition, uses `create or replace` when the signature does
   not change, and starts with a comment that names the migration it
   replaces.
7. **Heavy queries get a plan check.** A new graph walk, report, search or
   full-table query gets an `EXPLAIN (ANALYZE)` on realistic seed data,
   pasted in the pull request. Use the large seed (see below).
8. **Migrations go forward.** Never edit a merged migration; add a new one.
   Each file runs in one transaction. A new extension needs a note for the
   DBA in the migration and in `deploy/README.md`. Say in the pull request
   how to undo a data change, or why it cannot be undone.
9. **SQL is readable.** Each function starts with a comment: what it does and
   why. Name every CTE after what it holds. Split a function that grows past
   about 100 lines.
10. **Business rule errors use SQLSTATE `CMD01`** with a plain message.
    A write the caller's rights do not allow uses `CMD03` (403, ADR 0013);
    a change of the rights from a stale version uses `CMD04` (409); a value
    a uniqueness rule refuses uses `CMD05` (409, ADR 0024).
    Endpoints do not catch database errors; `store.session()` maps them to
    HTTP codes.
11. **Every write has a change set.** Open the session with a `Change`
    (actor, reason, ticket, roles), so history says who and why, and the
    database checks the rights of the roles. The change set (or, for any
    other request with sign-in on, `rights.set_caller()`) is the session's
    set-up statement; the request still runs one statement of its own.
    In a request, never read or write the schemas `cmdb`, `party` and
    `rights` outside `store.session()`: a request without the set-up
    statement runs as the owner and sees every organization.
12. **Telemetry names, never data.** The `name` given to `Session.fetch()` is
    a short, stable operation name. Never put SQL text, values or secrets in
    spans, metrics or logs.
13. **Every read follows the read scope.** Data of an organization is read
    as the caller, so the policies of migration 0016 filter it: no SECURITY
    DEFINER function returns rows of a table with a policy to a request,
    except the reviewed walks (`*_full`), whose result the statement joins
    to `cmdb.ci` as the caller and masks. A new table that holds data of an
    organization gets `enable row level security`, a policy for
    `cairn_scoped` and a grant; a new view gets `security_invoker = true`; a
    new SECURITY DEFINER function gets a fixed `search_path`, messages that
    name nothing, and its place in the list of `tests/test_tenancy_rls.py`.
    A new GET operation is in the leak suite of that file at once.

## Large seed for plan checks

`src/cairn/demo_large.sql` is a fictional estate of about 5,000 CIs and
13,000 relationships over 2 datacenters: servers, VMs, clusters, OpenShift
workloads, databases, applications, instances, business services and
software, with every HA mode and some missing HA data. Every name starts with
`demo-big-`. It is built with `generate_series`, without random values, so
every load gives the same data. No migration loads it.

Load it into a throwaway database, after the migrations:

```sh
export CAIRN_DATABASE_URL=postgresql://...  # a throwaway database, never a real one
python -m cairn.migrate
python -m cairn.demo --large
```

It also loads the small demo estate. Like `python -m cairn.demo`, it refuses
a database that holds CIs that are not demo data, and running it again adds
nothing. The load takes about 10 seconds and ends with `analyze`.

Then check the plan in `psql`. A SQL function that PostgreSQL does not inline
hides its plan: then explain the statement of `store.py` with real values,
or paste the body of the function with the parameters replaced by values.
For example:

```sql
explain (analyze, buffers)
select * from cmdb.impacted_by_set(
    array[(select id from cmdb.ci where name = 'demo-big-srv-0001')], 10);
```

Good CIs to start from: `demo-big-dc-1` (a datacenter, the widest walk),
`demo-big-srv-0001` (an ESXi host), `demo-big-srv-0241` (a database server),
`demo-big-app-0001` (an application). `tests/test_large_seed.py` loads the
seed and checks that impact and the single points of failure report stay
within a time limit.

Note: the single points of failure report takes 6 to 8 seconds on the large
seed (50,000 items). About 1.6 s of it is `cmdb.ha_eval`, the rest is the walk
per host. Before migration 0089 it took about
8 seconds: the planner expected 1 row from the CTE `inst` and got 5,227. The
fix is a `materialized` CTE that reads the instances once (see the comment
in the function). An empty `union all` branch that raised the estimate was
faster but made the impact test on 10,000 items slower, so it was dropped.
If a CTE of a recursive chain is estimated at 1 row, look for a nested loop
over it. The impact of a datacenter (`GET /cis/{id}/impact`)
takes about 1.2 seconds for 1.4 MB; the item page asks `summary=true` and gets
the counts by class in 0.2 seconds (`store.IMPACT_COUNTS`).

The effective criticality of a CI (`cmdb.effective_criticality`, ADR 0018)
walks the same graph: about 0.3 seconds from `demo-big-dc-1` and 20
milliseconds from `demo-big-srv-0001`. `tests/test_contacts.py` checks it,
and the owned items, as a trusted caller and as a scoped caller
(`cairn_scoped`); set `CAIRN_CONTACTS_EXPLAIN` to a file name to keep the
plans.

The location tree (`GET /locations/tree`, ADR 0019) takes about 10
milliseconds on the large seed, and the location path of a CI about 2.

The end-of-support report (`GET /reports/end-of-support`, ADR 0021) starts
from the models whose support ends within the window (index on
`catalog.product_model.end_of_support`), then reaches their items through
the indexes on `ci.product_model_id` and `ci.os_model_id`: about 30
milliseconds on the large seed, where every server has a model and an
operating system. The list of CIs filtered on the status takes about 40.
`tests/test_product_models.py` checks both on the large seed; set
`CAIRN_EOL_EXPLAIN` to a file name to keep the plans.

The dependencies (`cmdb.depends_on_set`, migration 0021, the reverse of the impact walk) take about 10 to 20
milliseconds from an application or a business service; the graph (`GET /cis/{id}/graph`) about 0.2 seconds from
`demo-big-dc-1` (3 steps, 3,000 CIs reached, 200 drawn; almost all of it in the impact walk) and 20 milliseconds from
`demo-big-srv-0001`. `tests/test_dependencies.py` checks them; set `CAIRN_GRAPH_EXPLAIN` to a file name to keep the
plans.

The duplicates report (`GET /reports/duplicates`, ADR 0024) groups the
identifiers by normalized value (index on `ci_identifier (kind,
normalized)`) and compares names within a class and the same digits with
`pg_trgm`: about 80 milliseconds on the large seed for all classes and 30
for virtual machines, where the seed gives every VM a host name and a MAC
address and 4 VMs share a host name. Adding a rule on the MAC address of the
2,000 VMs takes about 50 milliseconds, and the rule adds about 0.5
milliseconds to a write of a VM. `tests/test_identifiers.py` checks the
report on the large seed; set `CAIRN_DUPLICATES_EXPLAIN` to a file name to
keep the plan.

The addresses of a subnet (`GET /cis/{ci_id}/addresses`, ADR 0026) start
from the subnet and follow the index `ci_rel_in` to its `in_subnet`
relationships: the large seed has 2 subnets of 200 addresses, and
`tests/test_pack_network.py` keeps the list of one under 500 milliseconds.

The list of CIs leaves out the items in an obsolete lifecycle state (ADR 0027)
with a constant filter on the few states (a hashed subplan); the list and the
search keep their plans and time limits on the large seed
(`tests/test_tenancy_rls.py`, `tests/test_ui_backend.py`). The list of deleted
items (`GET /deleted-cis`) reads the partial index `ci_deleted`, newest first;
deleted items are few, so it stays small.

The runs of a source (`GET /sync-runs`, ADR 0028) start from the index
`run_source` (source, newest first). A batch of records is one upsert into
`run_record` on its primary key (run, type, key): 5,000 records per call at
most. Completing a run counts its staged records through that key, then
moves them to `source_record` in one upsert on (source, type, key); the index
`source_record_seen` (source, run, type) finds the records of one run later.

The job `recon.run` (ADR 0029) maps, matches and plans a run in three calls,
each one statement per step (`recon.prepare_run`, `recon.match_run`: one
statement per rule level, `recon.plan_run`), as the source with
`rights.set_caller`. `tests/test_recon_match_scale.py` sends 100,000 records
on the large seed and keeps each step under 30 seconds; on a developer
machine (PostgreSQL 16) prepare takes about 9 seconds (one set-based insert
into `run_item`, with the identifiers normalized as `cmdb.ci_identifier`
does), match about 3 (the index on `ci_identifier (kind, normalized)` for each
rule level) and plan about 8 (the changes of each matched
record, then the class rights and write scope once per class and
organization). The CTEs of one step carry the fields of the record, so the
work list is read once: an earlier form that joined back to it took 39
seconds in a nested loop. The functions `analyze` `run_item` after prepare
when the caller may (not when reading is by organization). Set
`CAIRN_RECON_EXPLAIN` to a file name to keep the times and plans (with
`auto_explain`).

Claims (ADR 0030) cost little on writes: two statement triggers on `cmdb.ci`
write the claims of edits by hand in one set-based insert per statement.
`tests/test_recon_claims_scale.py` measures them on the large seed: one item
per statement costs the same with or without them (under 1 ms of
difference), 2,000 items in one statement take about 3.7 seconds instead of
3.3 (3.9 instead of 3.5 when a sync writes them: no claim is written, but
the transition tables are still filled), the backfill of migration 0034 writes 37,000 claims in under 2
seconds, and the explain panel of an item (`recon.ci_sources_json`) takes
about 6 milliseconds through the primary key of `ci_attr_claim`, as a
trusted and as a scoped caller. The function that gives a priority
(`recon.claim_priority`) is declared `rows 1`: with the default estimate of
1,000 rows the planner turned on JIT compilation for the panel (0.7 seconds).
Set `CAIRN_CLAIMS_EXPLAIN` to a file name to keep the times and plans.

The apply step (ADR 0031) writes one batch of 1,000 records per transaction
(set-based: one statement per step for the whole batch) and runs a batch one
record at a time only when a record of it fails. `tests/test_recon_apply_scale.py`
sends the 100,000 records of the match test to a source with an approved
first run: mapping, matching, the plan and the apply of 97,504 new items
(104 batches) took about 204 seconds on the development container with
PostgreSQL 16; the limit of the test is 30 minutes. Set `CAIRN_RECON_APPLY_TIMES` to a file name
to keep the time and the counts. With migration 0063 the same run takes
about 75 seconds in the check image (PostgreSQL 18) instead of 175 to 230,
and writes the same rows: `plan_run` analyzes `run_item` once the actions are set (the
counts taken by `prepare_run` know no action, and the planner then expected
one record to create instead of 97,504), `apply_items` finds the claims a
source no longer gives by the items of the batch, `rights.roles_allow` keeps
one plan instead of planning at every call, and `cmdb.row_diff` flattens each
row once. What is left is the work of the row triggers of `cmdb.ci` and
`cmdb.ci_identifier`: about half a millisecond per new item with two
identifiers.

Version keys (`vuln.version_key`, ADR 0037) are plain PL/pgSQL with no
`search_path` setting, so a call stays cheap: about 20 to 40 microseconds
per key on PostgreSQL 16, whatever the scheme. `tests/test_vuln_packages.py`
computes 100,000 keys in one statement and keeps it under 60 seconds (about
3 seconds on a developer machine). `vuln.add_packages` reads each purl in
each of its three statements: 100,000 purls take about 13 seconds.

Software lists (ADR 0038) load in a few set-based statements, in one
transaction: an SBOM of 50,000 components takes about 8 seconds on
PostgreSQL 16, a replacement that changes one component about 6 seconds, and
the same file again about 0.5 seconds (only the hash is compared). "Below
version" (`vuln.installs_json`) and the software of an item read through the
indexes on `software_item (package_id, package_version_id)` and `list_ci
(ci_id)`: about 20 ms and 200 ms on that list. Every reader joins
`cmdb.ci` as the caller.

Matching (`vuln.run_match`, ADR 0042) is set-based, in one transaction, on
work tables of the dirty packages and items. `tests/test_vuln_match_scale.py`
builds 2,000 hosts with 100,000 installs of 50,000 versions and 2 million
ranges: the full match opens 200,000 exposures in about 9 seconds on
PostgreSQL 16, the full check (nothing to change) takes about 5, one new
SBOM is matched in 0.1 second, the daily snapshot takes 0.5. New exposures
are written with `on conflict ... do nothing` on the partial unique index of
the open ones: an anti-join on the table being filled, with its empty
statistics, took 4 minutes. The vulnerabilities of an item
(`vuln.ci_vulnerabilities_json`) read the exposures item by item (a lateral
sub-query kept apart with `offset 0`) and turn JIT off: with the 1,000 rows
the planner assumes for the walk, it compiled this 0.1 second read for 0.5
second. Set `CAIRN_VULN_MATCH_EXPLAIN` to a file name to keep the times and
plans.

The ranking of vulnerabilities (`vuln.vulnerabilities_json`, ADR 0043)
groups the open exposures the caller reads (joined to `cmdb.ci` as the
caller) with the reach of each exposed item (`vuln.ci_reach`, through its
policy): one hash join and one aggregate. `tests/test_vuln_page_scale.py`
builds the data of the match test (about 200,000 open exposures of 20,000
vulnerabilities on 2,000 hosts) with 500 instances and 100 business
services on top: the reach of the 2,000 exposed items (the nightly job,
batches of 200 walks) takes about 3 seconds on PostgreSQL 16, the ranked
list about 0.3 second as the owner and as a scoped caller, the CVE page
(one call of `cmdb.impacted_by_set_full` from the exposed items) and its
exposed items about 30 milliseconds. The read functions turn JIT off, as
`vuln.ci_vulnerabilities_json` does. Set `CAIRN_VULN_PAGE_EXPLAIN` to a
file name to keep the times and plans.

Fixed versions and missing patches (`vuln.ci_fixes_json`, `vuln.patches_json`,
ADR 0047) are read from the matches, with nothing stored. The view
`vuln.missing_patch` joins the open exposures with the versions the item
holds, their matches and the advisories of their first fixed version.
`tests/test_vuln_fixes_scale.py` adds 5,000 advisories to the data of the
match test (without its filler): the advisories the 2,000 hosts miss
(`GET /patches`) take about 1 second as the owner and as a scoped
caller on PostgreSQL 16 (one hash join of the 200,000 open exposures with
their versions and matches; the filter on a vulnerability is a branch of
its own, so that its estimates do not turn that join into nested loops),
the items of one advisory about 0.1 second,
and the fixes of one host about 40 milliseconds: the filters on the item
reach the view, so only its rows are read. Set `CAIRN_VULN_FIXES_EXPLAIN` to
a file name to keep the times and plans.

The licences of SBOM components (ADR 0048) are a column of
`vuln.software_item`: the Software page (`vuln.packages_json`) reads them in
the same scan of the items the caller reads, with one more aggregate per
package; the filter by licence is a hashed sub-plan on that aggregate. The
list of licences (`vuln.licences_json`) is one scan and one aggregate.

The records of a source (`GET /source-records`, ADR 0050) are read one
source at a time: the search scans the records of that source (a Git
source has 500 to 3,000) and pages them by type and key. With 5,000
records, a search and the first page of records to link take well under a
second on PostgreSQL 16 (`tests/test_record_links.py` keeps them under 5
seconds). The links of an item (`recon.ci_record_links_json`) read the
index `record_link_ci` for the item and, on an application, for the items
it contains.

The API map (`GET /cis/{ci_id}/api-map`, ADR 0051) walks one level per
step through the indexes `ci_rel_out` and `ci_rel_in`, as the caller, and
stops at 10 steps and 500 nodes. On the large seed (20 APIs in a chain of
consumers), the whole chain from an application or an API (10 steps) takes
about 5 milliseconds on PostgreSQL 16; the lists of an API or a component
(`GET /cis/{ci_id}/apis`) about 5 milliseconds. The impact and dependency
walks read one more key of `ci_rel.attrs` (the criticality of a consumer)
on the rows they already read: their plans do not change.

The filter engine (`POST /search/cis`, ADR 0052) builds one statement per
query (`cmdb.filter_sql`) and runs it as the caller, with a time limit of 10
seconds. On the large seed, a page takes about 3 to 30 milliseconds on
PostgreSQL 16, as the owner and as a scoped caller: a filter on a column, on
an attribute (the GIN index `ci_attrs_gin` serves "equals" on a list value
when it is selective), a part of the name (the trigram index), groups with
`not`, and a sort of all 5,800 items by end of support.
`tests/test_filter_engine.py` keeps each page under 5 seconds; set
`CAIRN_SEARCH_EXPLAIN` to a file name to keep the times and plans. To
explain a query by hand: `prepare q(jsonb, int, int) as <the text of
cmdb.filter_sql>;` then `explain (analyze) execute q('<query>', 50, 0);`.

Link tests, contact tests and identifier fields (migration 0057, ADR 0053)
are `exists` subqueries (or a `count(*)` compared with a number) on
`cmdb.ci_rel`, `party.ci_contact` and `cmdb.ci_identifier`. PostgreSQL turns
nested link tests into semi-joins from the inside out: a 3-level test
("servers that run an application owned by a team") starts from the
contacts (`ci_contact_party`) and walks up through `ci_rel_in`. On the large
seed a page takes about 1 to 15 milliseconds on PostgreSQL 16, as the owner
and as a scoped caller; `tests/test_filter_links.py` keeps each page under
5 seconds and writes its plans to `CAIRN_SEARCH_EXPLAIN` too.

Search inside attributes (the key `text` of a query and
`GET /cis?everywhere=true`, migration 0058) reads two GIN trigram indexes:
`ci_search_text_trgm` on `cmdb.ci_search_text(name, attrs)` (live items)
and `ci_identifier_value_trgm` on `lower(value)` of `cmdb.ci_identifier`.
The words of a query are intersected in one set, so each word is looked
up once. The set is a hashed subplan (`(c.id in (...)) is true`), not a
semi-join: under row level security PostgreSQL may not read the statistics
of a `LIKE`, guesses one row and could compare each item with each item of
the set (0.9 second for one unit of the large seed, growing with the square
of its size). On the large seed a page takes about 5 to 30 milliseconds
as the owner on PostgreSQL 16. A scoped caller cannot use the trigram
indexes: under row level security PostgreSQL applies the policy first and
never uses a function that is not LEAKPROOF (`LIKE` is not) as an index
condition. The search then reads the items of the caller's organizations
(index `ci_org_class`) and tests their text: about 50 to 90 milliseconds
for the 4,200 items of one unit and the shared ones. The same is true of
the name search of `GET /cis`. The identifiers of the large seed (4,800)
are read in 2 milliseconds without the index; it serves a larger table, for
the owner only. A scoped caller reads every row of `cmdb.ci_identifier`, of
every unit, and the policy checks the item of each row (about 7
milliseconds per word on the large seed): this part grows with all the
identifiers of the database, not only with those of the caller's units.
The indexes cost little: on the large seed they are built in about 0.1
second, and 2,000 items written in one statement take the same time with
and without them (5.5 seconds for an update, 2.4 for an insert, on
PostgreSQL 16; GIN puts new entries in its pending list first). The margin
is 30 % plus 1 second. `tests/test_filter_text.py` checks the plans, the
time of a page and the cost of writes; set `CAIRN_SEARCH_EXPLAIN` and
`CAIRN_SEARCH_WRITES` to file names to keep the plans and the times.

The export (`POST /exports/cis`, migration 0059, ADR 0054) is the one stated
exception to rule 4: one statement (`cmdb.search_rows`), many rows, each a
JSON array of texts, read by `Session.stream` through a server-side cursor
in blocks of 1,000 and written to the response as they come. The statement
is the one of the search (`cmdb.filter_sql`, mode `rows`), without paging,
plus one hash join with the paths of the organizations (a recursive walk of
the organizations the caller sees, as the CSV import does). The function
gives its rows when it has them all, so the limit of 100,000 rows and the
time limit (60 seconds) apply before the first row leaves. On PostgreSQL 16,
100,000 items with 8 columns take about 2 seconds as CSV (11 MB) and 3 as
Excel (6 MB), and the peak of Python memory is about 2 MB (CSV) and 5 MB
(Excel), the same as for 10,000 items. `tests/test_export.py` checks it;
set `CAIRN_EXPORT_TIMES` to a file name to keep the times and the memory.

Saved searches (`GET /saved-queries/{code}/items` and `/export`, migration
0060, ADR 0055) read the search by its unique code and run the statement of
the engine as above, in the same statement: the search adds one index read.
The list of searches (`GET /saved-queries`) checks each search against the
model (`cmdb.filter_check`, which builds the statement and throws it away:
about a millisecond each), so it pages at 500 searches. The export by URL
uses `Session.stream` and the limits of the export above, through
`cairn.cmdb.api.export_file`.

The data quality rules (job `reporting.quality_run`, migration 0061, ADR
0056) run in the worker as the owner of the tables, one rule per
transaction with a time limit of 60 seconds. Each rule is one statement
(`reporting.quality_run_rule`): the two statements of the engine (mode
`ids`: the items checked and the items in error), then data-modifying
parts that insert the new findings with `on conflict do nothing` (a
finding that stays is not written, so it keeps `since`), move the findings
of items that changed organization, delete the fixed ones and write the
counts of the day per organization. On the large seed (5,800 items) the
six seeded rules take about 5 to 60 milliseconds each on PostgreSQL 16
(the slowest is "past its end of support", which computes the status of
every active item), and a whole run about 0.15 second; a second run with
no change takes the same time and writes only the counts of the day.
`tests/test_quality_rules.py` counts the statements of the job (one per
rule, plus its time limit, a start and an end) and keeps each rule under 10
seconds; set `CAIRN_QUALITY_TIMES` to a file name to keep the times. The
reads (`GET /quality-rules`, `GET /quality/summary`) read the daily counts
of one day through their policy: one row per rule and organization.

The error list of a rule (`reporting.quality_items_json`, migration 0062)
is one statement as the caller: the findings of the rule through their
policy, joined to `cmdb.ci` (its policy too), counted and paged by name.
Its export (`reporting.quality_finding_rows`) is the same join read by
`Session.stream` in blocks, with the limits of every export (100,000 rows;
the function counts one row more and refuses the file past the limit,
before the first block is sent). `cairn.cmdb.api.export_file` asks the log
of API calls to keep every export (`keep_in_api_log`), also a GET without
the mark `LOGGED_GET`.

An item at a past date (`GET /cis/{ci_id}/state`, migration 0064, ADR
0057) is one call of `cmdb.ci_state_at` as the caller. It reads the
version of the item through the primary key of `cmdb.ci_history`, the
relationship versions through the btree indexes on the two ends of
`cmdb.ci_rel_history` (or through the GiST period index
`ci_rel_history_period` when few versions are valid at that time), the
other item of each relationship through the primary key again, and the
identifiers through `ci_identifier_history_ci`. Under row level security
PostgreSQL uses an index only for a LEAKPROOF condition: `=` on uuid is,
`->>` on jsonb is not. So the two ends of a relationship version are
generated uuid columns with their own indexes, not indexes on the JSON
expressions (with those, a scoped caller read every relationship version,
about 10 milliseconds on the large seed and growing with the whole
history). On the large seed with ten versions per item, the state of one
item takes 1 to 3 milliseconds on PostgreSQL 16, as the owner and as a
scoped caller. The GiST period indexes (`ci_history_period`,
`ci_rel_history_period`) serve "every version valid at a time", the list
of step 10. They cost nothing visible on writes: 2,000 item updates in
one statement take about 6 seconds with and without them (the margin of
the test is 30 % plus 1 second). `tests/test_item_at_date.py` checks the
plans, the time and the cost; set `CAIRN_STATE_EXPLAIN` and
`CAIRN_STATE_WRITES` to file names to keep the plans and the times.

A search or an export as of a date (the key `at` of a query, migration
0065, ADR 0057) is the statement of the filter engine with the versions of
`cmdb.ci_history` valid at that time in place of `cmdb.ci`. The owner reads
them through the GiST index `ci_history_period`; a scoped caller through
the policy of `ci_history` (the range operator `@>` is not LEAKPROOF, so
no index serves it under row level security). Link tests, the column of
linked items and the other end of a relationship use LEAKPROOF comparisons
(`valid_from <= T and valid_to > T`) on the primary key of `ci_history`
and the indexes on the two ends of `ci_rel_history`; identifiers use
`ci_identifier_history_ci`. The time is read with `cmdb.filter_at($1)`, an
inlined SQL function, so the planner knows it. On the large seed with ten
versions per item a page takes 20 to 500 milliseconds as the owner and 40
to 400 as a scoped caller (PostgreSQL 16; the limit is 10 seconds).
`tests/test_search_at_date.py` checks it; set `CAIRN_SEARCH_AT_TIMES` to a
file name to keep the times and the plans.

The numbers of a dashboard (`GET /dashboards/{code}/data`, migration 0066,
ADR 0059) are one statement as the caller: `reporting.dashboard_data_json`
reads the dashboard and runs, for each widget, the statement of the engine
(`cmdb.search_count`, `cmdb.search_groups`, `cmdb.search_json`) or the
daily counts of the data quality rules, with a time limit of 15 seconds.
The counts per group (`cmdb.filter_group_sql`) read the items of the query
once (mode `hit` of `cmdb.filter_sql`), compute the key of each item, group
and rank them: one scan of the items the caller reads. On the large seed
the seeded Overview (8 widgets, 7 of them over all the items) takes about
50 milliseconds on PostgreSQL 16 as the owner (5,800 items) and as a scoped
caller (4,200 items), and 85 through the API; the groups by end-of-support
status, the slowest, about 35.
`tests/test_dashboards.py` keeps it under 5 seconds; set
`CAIRN_DASHBOARD_TIMES` to a file name to keep the times and a plan.
The preview of the editor (`POST /dashboards/preview`, migration 0067) is
the same work on widgets sent in the body
(`reporting.dashboard_preview_json`), with the same time limit; it writes
nothing.

The preview of a delete and the bulk delete (`POST /bulk/cis/delete`,
migration 0068, ADR 0060) run as the caller. The preview
(`cmdb.delete_preview`) reads the items by their primary key, their
relationships through the indexes `ci_rel_out` and `ci_rel_in`, the impact
walk from the whole set (`cmdb.impacted_by_set_full`, once), and the counts
the modules publish (`<schema>.ci_delete_effects`), each through the index on the
item of its table. The delete is one `update` of the set: the row triggers
check the rights, write the versions and delete the relationships. On the
large seed, the preview of 2,000 items takes about 0.5 second and their
delete about 5.5 seconds as the owner on PostgreSQL 16, the same order as
the 2,000 updates of the claims test. `tests/test_bulk_delete.py` keeps
each under 20 seconds; set `CAIRN_BULK_TIMES` to a file name to keep the
times.

The bulk modify (`POST /bulk/cis/update`, migration 0069) works the same
way. The preview (`cmdb.update_preview`) reads the items by their primary
key, computes the changed fields of each item in SQL, the rights once per
class and organization, and the claims of the sources once for the whole
set (`recon.source_claims`, through the primary key of
`recon.ci_attr_claim`). The change is one `update` of the items whose
values change. On the large seed, the preview of 2,000 items takes about
0.5 second and their change about 3.2 seconds as the owner on PostgreSQL
16. `tests/test_bulk_update.py` keeps each under 20 seconds.

The notes and the web links of an item (`GET /cis/{ci_id}/notes`,
`GET /cis/{ci_id}/links`, migration 0079, ADR 0067) are read by `ci_id`
through the indexes `note_ci` and `link_ci`, also as a scoped caller: the
policy of each table asks that the item is visible (`cmdb.ci_info`), and
uuid equality is LEAKPROOF, so row level security keeps the index.
`tests/test_collab_tenancy.py` checks the plan with 3,000 notes on other
items.

The files of an item (`GET /cis/{ci_id}/attachments`, migration 0080, ADR
0068) are read the same way, through the index `attachment_ci`, and never
read their bytes, which are in `collab.attachment_blob`. A download
(`GET /attachments/content?id=`) reads one row of each table by primary
key, in the binary format (`Session.fetch_row`), so a `bytea` is not sent
as hex text twice its size. An upload is one statement
(`collab.add_attachment`) with the bytes as a binary parameter.

The ticket links of an item (`GET /cis/{ci_id}/tickets`, migration 0081,
ADR 0069) are read by `ci_id` through the unique index `ci_ticket_once`,
and the items of one ticket (`GET /tickets?system=&ref=`) through
`ci_ticket_ref`, also as a scoped caller (`tests/test_collab_tickets.py`
checks the plan with 3,000 links on other items). The ticket tools hold no
data of an organization: every caller reads them. The links of the
tickets of changes in the history of an item (`GET /ticket-links?ref=`)
read only the default tool, once for at most 100 references.

The events (migration 0082, ADR 0070) cost nothing on writes: the flag
`cmdb.change_set.events_pending` and its partial index are written once per
change set, not per row. `tests/test_notify_events_scale.py` measures 2,000
item updates in one statement on the large seed: 3.3 seconds with and
without the migration on PostgreSQL 16 (the margin is 30 % plus 1 second).
One pass of the collector (`notify.collect`, in the worker, as the owner)
takes the pending change sets with `for no key update skip locked`, reads
their history through the BRIN indexes on `valid_from` (from the start of
the oldest change set on: history has no index on the change set, and gets
none) and the rows of `collab` through the indexes `note_change_set` and
`history_change_set`: the 2,000 events of that update take about 0.1
second. The list (`GET /events`) reads `notify.event` newest first through
its primary key (or `event_type`, `event_org`, `event_ci` for a filter),
one row more than the page instead of a count; its estimated cost stays
under `jit_above_cost` as the owner and as a scoped caller with 20,000
events of another unit (`tests/test_notify_tenancy.py`). Set
`CAIRN_NOTIFY_WRITES` to a file name to keep the times.

The webhooks (migration 0083, ADR 0071) add one statement to a pass of the
collector: `notify.match` joins the events just inserted with the enabled
triggers (by type, and by the subtree of the organization of each trigger,
`party.organization_subtree`) and inserts their deliveries, in the same
transaction. The sender takes due deliveries through the partial index
`delivery_due` (`state = 'queued'`) with `for update skip locked`, 20 at a
time, and records each outcome with one statement. The pages read a
webhook's deliveries through `delivery_webhook`, newest first, one row more
than the page. Every call of the API on webhooks and triggers is one
statement, as the caller, under the policies `notify.may_manage`.

The triggers with a scope and a condition (migration 0084, ADR 0072) keep
the pass set-based: `notify.match` reads the candidates of every live
trigger in one statement (type, origin, organization subtree, class
subtree), then runs one statement per trigger with a condition: the text
of `cmdb.filter_sql(query, 'ids')`, with the query as `$1`, joined with the
items of its events only (`x.id = any ($3)`, the primary key of
`cmdb.ci`). `tests/test_notify_triggers_scale.py` matches 10,000 events
with 20 triggers in one pass in about 6 seconds on PostgreSQL 16 (limit 30
seconds), every statement under `jit_above_cost`, and no scan of the whole
`cmdb.ci`. Set `CAIRN_NOTIFY_MATCH` to a file name to keep the times.

## Known gaps

These are open owner decisions, not rules yet:

- Migrations have no down steps. Forward only, written in an ADR, is the
  recommendation.
- Functions and views are spread over migrations. Keeping one file per
  object, re-applied on every deploy, needs a change to `cairn.migrate`.
- `PATCH /cis/{id}` checks `row_version` only when the client sends it. The
  web UI always sends it; other clients may not.
