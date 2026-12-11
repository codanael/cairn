# ADR 0058: Data quality rules run on the whole CMDB, results belong to the item's organization

- Status: proposed
- Date: 2026-12-11

Number: the design of phase 6 planned ADR 0054 for this decision. It merged
as 0056, at the same time as ADR 0056 on the CVE check, so it was renumbered
to 0058.

## Context

Roadmap item 6.4, step 7 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.0, 3.3 and 6).
A data quality rule finds the items that are wrong ("an active application
with no owner"). People want the list of wrong items, how long each has
been wrong, and a count per day for a trend. The owner decided (design
section 7): the words are "Data quality" (the module `audit` is the log of
API calls); six example rules are seeded, turned on, at severity medium;
the daily counts are kept for ever; the rules run every night in the
worker as the owner, and each finding carries the organization of its item
and is filtered by a policy.

Two questions are hard to change once findings are stored: whose view of
the CMDB a rule sees, and how a stored rule becomes SQL.

## Decision

### A rule is two queries of the filter engine

`reporting.quality_rule` stores a scope (a query of the engine, without
columns and sort: the items the rule checks) and a test (a filter of the
engine). `test_finds` says which items are wrong: those of the scope that
match the test (`errors`), or those that do not (`valid`; an item without
the field does not match). Severity (`low`, `medium`, `high`) is only for
sorting.

The rule stays JSON. The functions of
[ADR 0052](0052-one-filter-engine-compiled-in-the-database.md) build its
SQL: `reporting.rule_query` puts the scope and the test in one query
(`where = {"and": [<scope>, <test>]}`, or `{"not": <test>}`), and the new
mode `ids` of `cmdb.filter_sql` gives the id and the organization of each
item. The items checked are the same query with `where = {"and":
[<scope>]}`: the paths of the scope are the same in both, so both texts
run with the full query as their only parameter. No value of a rule ever
enters the text; Python builds no SQL.

### The run sees the whole CMDB

The job `reporting.quality_run` runs in the worker. The worker connects as
the Cairn database user, the owner of the tables, and opens no caller (no
`rights.set_caller`, no change set). The tables do not FORCE row level
security, so the owner reads every organization. This is how the worker
has always run (migration 0009, ADR 0010); no SECURITY DEFINER function is
added, and the engine functions stay SECURITY INVOKER.

So a finding is true for the whole CMDB. "This application has no
instance" is never a side effect of what one caller may see, and two people
of two units never get two different answers for the same item.

### Results belong to the organization of the item

`reporting.quality_finding` (rule, item, `org_id`, `since`) and
`reporting.quality_daily` (rule, day, `org_id`, checked, errors) carry the
organization of the item at the run. Their policies for `cairn_scoped` are
those of `cmdb.ci` (`org_id = any (rights.read_orgs())`), so a person reads
the findings and the counts of the items they may read, and no count of
another unit. `reporting.quality_run` is global and holds no count of
items: only the number of rules run and broken. Rules are global too:
every role reads them.

### One statement per rule, set-based

For each rule that is on, the job runs one call of
`reporting.quality_run_rule` in its own transaction, with a time limit of
60 seconds. The call runs one statement: it reads the items checked and
the items in error, inserts the new findings (`on conflict do nothing`, so
a finding that stays keeps its `since` and is not written), moves the
findings of an item that changed organization, deletes the fixed ones and
writes the counts of the day per organization. A second run with no change
writes only the counts of the day. A rule that fails (a deleted attribute,
a hostile stored query, the time limit) is marked `broken` with a plain
message and keeps its findings; the other rules go on.

### Only administrators write rules

The trigger `quality_rule_0_rules` refuses every write of a caller who is
not an administrator (CMD03, 403), needs a change set, and checks the
scope and the test with the engine (CMD01, 422). Each write is a version in
`reporting.history`. Turning a rule off, or changing its scope or test,
deletes its findings; its daily counts stay. The run writes only `state`
and `problem`, without a change set: `cairn_scoped` has no grant to write
these tables, and the trigger lets such a write pass only for the owner
with no caller and no change set (the worker). The result of the job
(read by every role in `GET /jobs`) holds no count of items.

## Consequences

- A rule with a link test can tell the owner of an item something about a
  linked item of another unit ("a critical service depends on your
  server"). Only administrators write rules, and a finding only says "item
  X breaks rule R" for an item the reader may read. This is accepted.
- The counts of a person are those of the items they may read at the last
  run: an item that moved since counts where it was.
- `since` is the time of the run that first found the item wrong, not the
  time the item became wrong.
- Daily counts are kept for ever: one small row per day, rule and
  organization. Deleting a rule deletes its counts; turning it off keeps
  them.
- Step 8 (migration 0062) adds the reads of the screens: the error list of
  a rule, its export and the rules of an item. They run as the caller (the
  policy of `quality_finding` and a join to `cmdb.ci`), so the list, the
  file and the item page of a unit hold only its own findings. The export
  uses the export of ADR 0054 and is in the log of API calls, like every
  export.
