# Phase 7, step 8: email

## Why

Roadmap item 7.3 (second part): the notifications in Cairn must also
reach people by email, through the mail server of the estate, without a
flood after a bulk change and without the address of a person in any log.

## What changes

- Migration 0086: `notify.person_setting` (mentions, my items, the other
  notifications, the language of the mails); the channel `email` in
  `notify.delivery` (the person, never the address; at most 20 lines and
  the count of the others); `notification.mail_pending`;
  `notify.queue_emails`, `notify.take_emails`, `notify.record_email`,
  `notify.queue_test_email`; the published function `party.person_email`;
  `notify.collect` takes whether email is on.
- `src/cairn/notify/mail.py` (smtplib, plain text, TLS checked, time
  limits) and `src/cairn/notify/texts.py` (English and French); the
  settings `CAIRN_SMTP_*`; the pump sends the mails after the webhooks.
- API: `GET`, `PUT /me/notification-settings`; `GET
  /notification-channels`; `POST /notification-channels/email/test`.
- UI: the page "Notification settings". Helm values and deploy/README.md.
- ADR 0074.

## Out of scope

- Mentions and alerts before a date (steps 9 and 10): their lines follow
  the settings of this step when they come.
- HTML mails and a daily digest (question 12 of the design).
