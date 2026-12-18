# Phase 7, step 4: events from change sets

## Why

Roadmap item 7.2: webhooks and notifications (steps 5 to 9) need events
("item X was changed"), each with the organization it belongs to, so that
unit B never gets an event of unit A. A write of 2,000 items already takes
3 to 6 seconds, and a first sync writes 100,000 items: an event must cost
nothing on the write path. The design of phase 7 (section 2.4) chose to
read the events from history in the job worker.

## What changes

- Migration 0082: `cmdb.change_set.events_pending` and
  `cmdb.take_pending_changes`; `cmdb.events_of` and `collab.events_of`
  (one function per module, fixed name and columns); the schema `notify`
  with `notify.setting`, `notify.event` (policy for `cairn_scoped`:
  `org_id = any (rights.read_orgs())`), `notify.collect_rule`,
  `notify.collect` and `notify.cleanup`; the schedules `notify_pump`
  (every minute) and `notify_cleanup` (daily).
- The module `cairn.notify`: the jobs `notify.pump` (collect only in this
  step) and `notify.cleanup`, and `GET /events?type&organization&ci_id&limit&offset`.
- UI: the page "Events" (`events-page.ts`, Administration area, group
  System), loaded on first use.
- ADR 0070.

## Out of scope

- Triggers, webhooks, deliveries and notifications (steps 5 to 9). Until
  step 6, the volume guard is the setting `collect_origins` (every origin
  but `sync`).
- Events of work without a change set (feeds, data quality, date alerts).
