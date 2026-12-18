# Phase 7, step 10: alerts before a date

## Why

Roadmap item 7.3 (fourth part): people must learn that the end of support
of an item, or another date, comes near, with no one watching a report.

## What changes

- Migration 0088: `notify.date_alert` and `notify.date_alert_sent`, pending
  events (`notify.emit`), the type `date.approaching`, the lines of kind
  `date_alert`, a new `notify.collect`, the preview, the nightly job
  `notify.date_alerts` (02:15 UTC), two alerts that are off.
- API (administrators): `GET`, `POST /date-alerts`, `POST /date-alerts/preview`,
  `GET`, `PATCH`, `DELETE /date-alerts/{code}`. `cairn.notify.api.emit`.
- UI: the page "Alerts before a date" and the sentence of the new lines.
- ADR 0076.

## Out of scope

- Editing the condition of an alert in the page (the API has it).
- Alerts for a date that has passed.
