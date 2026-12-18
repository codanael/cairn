# ADR 0074: Email in plain text, one mail per person and pass

- Status: accepted
- Date: 2026-12-17

## Context

Roadmap item 7.3 (second part): the notifications in Cairn (ADR 0073) must
also reach people by email. Cairn runs on premises: the mail server is the
one of the estate, set by the deployer. A bulk change must not flood
anyone, an item name must not change a mail, and an email address is
personal data that must stay out of logs. The owner chose plain text, one
mail per pass, no daily digest (question 12 of the phase 7 design).

## Decision

- **Standard library only**: `smtplib` and `email.message`
  (`src/cairn/notify/mail.py`), run by the job worker in a thread. No new
  dependency.
- **Settings of the deployer**, read by the API and the worker:
  `CAIRN_SMTP_HOST`, `CAIRN_SMTP_PORT` (587), `CAIRN_SMTP_TLS` (`starttls`
  by default, or `tls`; `none` only for a server on the same machine),
  `CAIRN_SMTP_USER`, `CAIRN_SMTP_FROM` (a plain address, required with a
  host). The password is the secret named `smtp-password`, read by
  `read_secret` at each mail, given to the worker only. TLS is always
  checked: the system authorities plus `CAIRN_CA_BUNDLE`, TLS 1.2 at least
  (`cairn.net.tls_context`, shared with webhooks). Time limits: 10 seconds
  for each wait, 30 seconds for one mail in every step (name lookup,
  connection, TLS handshake, STARTTLS, sign-in, send). The timer starts
  before anything else and shuts the TCP socket (a copy of it, so it still
  works after TLS took the first one); no connection waits past it; the
  name of this side in EHLO is the domain of the sender (no name lookup of
  its own); the pass waits for one mail at most 31 seconds, so a name
  lookup that hangs cannot hold it, and that thread stops before it
  connects. So one mail never runs past the lease of 5 minutes. With
  no host the email channel is off: **nothing is queued**, and the page
  "Notification settings" says "Email is not set up".
- **Plain text, UTF-8**, with the policy `email.policy.SMTP`. Every text
  of the data is put on one line before it goes into the mail (control and
  invisible characters become a space), and the policy refuses a header
  with a line end, so CR or LF in an item name cannot add a header.
- **The outbox of webhooks** (`notify.delivery`, ADR 0071) gets the
  channel `email`, with `person_id`, `notification_ids` (at most 20) and
  `more_lines`. **The address is never stored**: the worker reads it when
  it sends (`party.person_email`, published by the module party), gives it
  only to the SMTP server, and writes it in no log line, span or error.
- **One mail per person and pass.** A new line of `notify.notification`
  waits (`mail_pending`); in the transaction of the pass,
  `notify.queue_emails` clears the flag of every waiting line and, when the
  channel is on, queues one mail per person with the lines they want: at
  most 20 lines, then "and N more". A person with no address gets none.
- **Retries as webhooks**: a 2xx answer is sent; 4xx, a broken connection
  or a time limit are tried again after 1 min, 5 min, 30 min, 2 h, 6 h,
  12 h and 24 h, then failed; a 5xx answer fails at once (also as the
  first line of the server: any greeting but 220 is its answer). Taken
  with `skip locked` and a lease, inside the deadline of the run of
  `notify.pump`, after the webhooks.
- **Only plain ASCII addresses**: one `@`, no space, comma, quote, `<` or
  `>` (so `x<evil@e.example>` never goes to `evil@e.example`). Any other
  address fails at once with `bad_address`, and nothing is sent.
- **Every failure is a short code** in `last_error` of the delivery, in
  the log line "email not sent" (`error_code`, `smtp_code`) and in the
  span `smtp send` (`error.type`): never the text of an exception, which
  may hold the address or the password. No exception of one mail leaves
  the pass: the other mails go on, and the run of `notify.pump` ends well.
- **A setting to fix is a failure of each mail, not of the job.** The
  codes `tls` (the certificate or the TLS mode), `starttls_missing` (the
  server offers no STARTTLS), `auth_missing` (a user is set but the server
  offers no sign-in), `auth_not_ascii` (smtplib sends the user and the
  password in ASCII only), `secret_missing` (no secret `smtp-password`),
  `smtputf8_missing` (a sender that is not ASCII), and the answer 535 (a
  wrong password, `smtp_refused` with `last_status` 535, failed at once as
  every 5xx) are recorded on each mail. Mails with a code that can pass
  are tried again on the schedule above, so a fix within 24 hours lets
  them go. An administrator sees them with the test mail of the page
  "Notification settings" (then the row of `notify.delivery`), in the
  warnings "email not sent" of the worker and in the metric
  `cairn.email.sent` (`cairn.email.outcome` `retry` or `failed`). The job
  `notify.pump` itself does not fail for them.
- **Settings of a person** (`notify.person_setting`, one row, the defaults
  without it): `email_mentions` (on), `email_my_items` (off),
  `email_alerts` (on), `language` (`en` or `fr`, the language of the
  mails; texts in `src/cairn/notify/texts.py`). Which setting decides a
  line: a mention follows `email_mentions`; a line of the seeded trigger
  `my-items` follows `email_my_items`; **every other line** (the other
  triggers that notify, which an administrator made to tell people; the
  alerts before a date; the lines of the system) follows `email_alerts`.
  The lines of a mail are read again when it is sent: a person who turned
  email off, or lost access to the organization, gets nothing.
- **API**: `GET` and `PUT /me/notification-settings` for every role, the
  read-only roles too (the mark `x-cairn-own-notification-settings`); each
  person reads and writes only their own row (policy `person_setting_own`).
  `GET /notification-channels` (administrators: is email set, which hosts
  webhooks may call, never a secret) and `POST
  /notification-channels/email/test` (a test mail to the administrator's
  own address, sent by the worker). Personal settings have no history: the
  log of API calls keeps who saved them.
- **UI**: the page "Notification settings" (`/notification-settings`,
  lazy), in the Administration area for administrators (the channels) and
  reached by everyone from the bell panel and the page "Notifications".

## Consequences

- People get their notifications by mail with no new service and no new
  dependency; the deployer sets the server once.
- `email_my_items` is off by default, as the design says: a person who
  wants the mails of "my items" turns it on. The line in Cairn is made
  either way.
- A mail can go twice when a worker stops between the send and its
  record (at least once, as webhooks).
- Undo: drop the functions and the table of migration 0086, the column
  `mail_pending` and the email columns of `notify.delivery` (after deleting
  its email rows), put back the checks of migration 0083 and
  `notify.collect(int)` of migration 0085.
