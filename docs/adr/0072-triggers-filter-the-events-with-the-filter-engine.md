# ADR 0072: Triggers filter the events with the filter engine

- Status: accepted
- Date: 2026-12-17

## Context

Roadmap item 7.2: a receiver needs only some events, for example "the
changes of the critical applications of unit A, made in the web UI". Step 5
(ADR 0071) made triggers with event types and an organization. The design
of phase 7 (section 2.5) adds origins, a class and a condition, and ADR
0070 left a setting as the volume guard until triggers exist. A condition
must be built with the same screen as a search, and it must not let a value
of a trigger reach the text of an SQL statement.

## Decision

- **Columns of `notify.trigger`** (migration 0084): `origins` (default:
  every origin but `sync`), `class_code` (the class and its subclasses; no
  foreign key, the class is in the module cmdb), `condition` (a `where` of
  the filter engine of ADR 0052, as JSON), `state` (`ok` or `needs_fix`)
  and `problem` (why, in words). The action stays `webhook`: step 7 widens
  the two checks of the action and adds a column for its recipients, with
  no rewrite of the table.
- **The condition runs through the filter engine**, as the data quality
  rules do (ADR 0058): `cmdb.filter_check` on save (CMD01, 422 with the
  place in the condition), and `cmdb.filter_sql(query, 'ids')` in the pass,
  run with `execute ... using` and the query as `$1`. The query is the class
  of the trigger, its condition and `include_obsolete`. The engine text is
  joined with the items of the events only (`c.id = any ($3)`), so the
  pass reads those items by their primary key.
- **The condition is tested on the item as it is at the pass**, not as it
  was at the event: the item has no other row to test, and the pass comes
  within about a minute. A deleted item has no live row: `ci.deleted` is
  tested on its type, origin, organization and class only.
- **Matching** (`notify.match`, in the transaction that inserts the
  events): one statement for every live trigger (type, origin, the subtree
  of its organization, the subtree of its class); then, per trigger with a
  condition, one statement; then its deliveries of at most 100 events of
  one organization. The tenancy rule of ADR 0071 does not change: a
  `shared_read` organization outside the subtree of a trigger gets nothing
  sent to it.
- **A trigger that needs a fix is skipped, not failed.** When its class is
  gone or its condition no longer fits the model (an attribute or a value
  removed), the pass sets `needs_fix` with the message of the engine (a
  place, never a value), skips it and goes on. The events of that time are
  not sent to it later. A pass that finds it right again, or a save of its
  class or condition, sets it back to `ok`. This bookkeeping is written by
  the worker without a change set and is not a version in `notify.history`;
  only the worker may write it (CMD03 for anyone else). An error that is
  not the fault of the condition (SQLSTATE class 40, 53, 57, 58 or XX, such
  as a deadlock or a cancel) is not "needs a fix": the whole pass rolls back
  and the next pass tries again. The pass writes the state only when the
  trigger still has the `row_version` it read, so it never overwrites a fix
  saved at the same time.
- **The volume guard is the triggers.** `notify.collect_rule` gives the
  origins and the types of the enabled triggers, and `notify.collect` keeps
  an event only when one enabled trigger listens to its type from its
  origin (the pair). With no enabled trigger, no event is made. The setting
  `collect_origins` goes. The page "Events" shows only events that a
  trigger listens to.
- **The page "Triggers"** (`triggers-page.ts`, lazy) uses the condition
  builder of the search screen. The form "Add a webhook" keeps its simple
  first trigger (types and organization: one form gives a working webhook)
  and the page "Webhooks" links to "Triggers" for the rest.

## Consequences

- A receiver gets only what it asked for, and a first sync makes no event
  unless a trigger asks for `sync`.
- An install with no trigger keeps no event: the page "Events" stays empty
  until a trigger is on. Tests that need events add a trigger that listens
  to everything (`listen_to_everything` in `tests/test_notify_triggers.py`).
- A condition that a change of the model breaks stops sending without a
  sound in the logs: the page says "Needs a fix". The notification to
  administrators comes with step 7.
- 10,000 events and 20 triggers are matched in one pass in about 6 seconds
  on PostgreSQL 16 (`tests/test_notify_triggers_scale.py`).
- Undo: create again the functions of migrations 0082 and 0083 named in
  migration 0084 and the setting `collect_origins`, and drop the five
  columns. Triggers keep their types, organization and webhook.
