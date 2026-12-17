# Phase 7, step 7: notifications in Cairn (the bell)

## Why

Roadmap item 7.3 (first part): people must learn in Cairn that something
happened to their items, such as "my application was retired", with no
webhook. Step 6 left the action of a trigger as `webhook` and planned a
column for recipients.

## What changes

- Migration 0085: the action `notify` with `recipients` (people, teams,
  contact roles of the item) and `lifecycle_to` on triggers; the table
  `notify.notification`, one line per person, trigger, change set and
  organization; `notify.tell` in the pass; `notify.person_reads`; the
  published functions `party.people_of` and `party.person_subject`; the
  seeded trigger "my items" (off); the setting `notification_days`.
- API: `GET /notifications`, `GET /notifications/unread-count`,
  `POST /notifications/read`; the trigger endpoints take the action, the
  recipients and `lifecycle_to`.
- UI: the bell of the top bar, its panel, the page "Notifications"; the
  form of a trigger chooses its action and recipients.
- ADR 0073.

## Out of scope

- Mail, mentions and alerts before a date (the rest of 7.3).
