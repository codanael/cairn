# Phase 7, step 6: triggers with a scope and a condition

## Why

Roadmap item 7.2: a receiver must get only the events it needs: the
changes of the critical applications of its unit, not every change of the
estate. Step 5 made triggers with event types and an organization only. The
design of phase 7 (section 2.5) adds origins, a class and a condition of
the filter engine, and step 4 left a setting as the volume guard "until
triggers exist".

## What changes

- Migration 0084: `notify.trigger` gets `origins` (default: every origin
  but `sync`), `class_code` (with subclasses), `condition` (a `where` of the
  filter engine), `state` and `problem` ("Needs a fix").
- `notify.collect_rule` and `notify.collect`: an event is built only when
  an enabled trigger listens to its type from its origin. The setting
  `collect_origins` goes.
- `notify.match`: one statement for type, origin, organization subtree and
  class subtree; one more per trigger with a condition (`cmdb.filter_sql`,
  mode `ids`, read by primary key); `ci.deleted` is not tested on the
  condition; deliveries of at most 100 events. A trigger whose class or
  condition no longer fits the model is marked and skipped.
- The trigger endpoints take and give the new fields; a condition or class
  that does not fit is refused (422).
- UI: the page "Triggers" (`triggers-page.ts`), loaded on first use, with
  the condition builder of the search screen. The Webhooks form keeps its
  simple first trigger and links to the page.
- ADR 0072.

## Out of scope

- The action `notify` and its recipients (step 7).
- Values of the item in the call (question 3 of the design).
