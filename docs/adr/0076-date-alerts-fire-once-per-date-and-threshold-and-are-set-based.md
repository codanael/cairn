# ADR 0076: Date alerts fire once per date and threshold, in one statement

- Status: accepted
- Date: 2026-12-18

## Context

Roadmap item 7.3 (fourth part): tell people before the end of support of an
item, or before another date (the end of a licence). Three things are hard
to undo later:

- A nightly job must not tell the same date twice, also after a retry, a
  restart or a missed night, and must tell again when the date changes.
- An estate has thousands of items. One night must be one statement per
  alert, not one call per item, and 300 items must not make 300 lines.
- A person must not learn about an item of an organization they may not
  read.

## Decision

- **`notify.date_alert_sent`** holds `(alert, item, date, days)` and is
  unique. A night inserts the rows it fires with `on conflict do nothing`
  in the same statement that makes the events, so a retry or a second
  worker fires nothing more (an advisory lock per alert also stops two
  runs at once). A changed date is a new key, so it can fire again. A row
  whose date has passed is deleted.
- **The rule is "at most N days left".** Only the smallest threshold
  reached fires, and a past date never fires. A missed night is caught up
  the next night; an item first seen with 25 days left and `{90, 30, 7}`
  gives one alert (30).
- **One set-based statement per alert** (`notify.date_alert_run`): the
  scope is a query of the filter engine (ADR 0052), the date is read
  through `cmdb.filter_field`. The job runs one transaction per alert with
  a time limit of 60 s. A scope that no longer fits the model sets
  `state = needs_fix` and skips that alert only, as triggers do.
- **Events outside a change set** wait with `notify.event.pending` and are
  taken by the next pass of the pump (`skip locked`, 10,000 at most).
  `cairn.notify.api.emit` is the way for a module with no change set.
  The type is `date.approaching`.
- **One line per person, alert, night and organization** (a unique index),
  with the count of items. A person gets a line only for an organization
  they may read (`notify.person_reads`), checked when the line is made and
  again when the mail is queued (ADR 0074). The lines follow the email
  setting for other notifications.
- **Administrators only**, as triggers. Preview runs as the caller and
  writes nothing.

## Consequences

- No alert for a date set in the past, and no "overdue" reminder: nothing
  is repeated for a date that has gone.
- The page keeps the condition of an alert made through the API but does
  not edit it (the class and the organization are enough for now).
- Undo is in the header of migration 0088.
