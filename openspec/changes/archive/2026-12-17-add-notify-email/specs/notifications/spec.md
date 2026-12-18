# Delta for notifications

## ADDED Requirements

### Requirement: Notifications by email

When the deployer sets a mail server (`CAIRN_SMTP_HOST`), a pass SHALL
queue at most one email per person: the lines of the pass that the person
wants by email, at most 20 of them, and "and N more" for the others. A
mail SHALL be plain text, in the language of the person (English or
French), with links built from `CAIRN_PUBLIC_URL`. With no mail server,
nothing SHALL be queued. The address of a person SHALL be read when the
mail is sent and SHALL NOT be stored in a delivery, nor written to a log
line or a span. A temporary answer (4xx) SHALL be tried again on the
schedule of webhooks; a permanent answer (5xx) SHALL fail at once. An
address that is not a plain ASCII address SHALL fail at once, and nothing
SHALL be sent for it. One mail SHALL end within its time limit in every
step, and the text of an error SHALL NOT be kept, only a short code. TLS
SHALL be checked; `none` SHALL be accepted only for a server on the same
machine. A name of the data SHALL NOT add a header to a mail.

#### Scenario: AC1 one mail with a link

- **WHEN** a trigger tells a person with an address of a new item
- **THEN** one plain-text mail goes to them, with a link to the item that
  starts with `CAIRN_PUBLIC_URL`

#### Scenario: AC2 no flood

- **WHEN** one pass makes 20 lines for one person
- **THEN** one mail holds the 20 lines; with 25 lines it holds 20 and
  "and 5 more"

#### Scenario: AC3 retries

- **WHEN** the server answers 451
- **THEN** the mail is tried again one minute later; with 550 it fails at
  once

#### Scenario: AC4 no mail server

- **WHEN** no SMTP host is set
- **THEN** a pass queues no mail and the settings say email is not set up

#### Scenario: AC5 the address stays private

- **WHEN** mails are sent and tried again
- **THEN** the address is in no log line, span or delivery row

#### Scenario: AC6 a header cannot be added

- **WHEN** an item name holds CR or LF
- **THEN** the mail has no other header than those Cairn sets

### Requirement: Email settings of a person

Every person SHALL choose which notifications come by email (mentions,
"my items", the other notifications) and the language of the mails, with
`GET` and `PUT /me/notification-settings`; the read-only roles too. A
person SHALL read and write only their own settings. Defaults: mentions
and the other notifications on, "my items" off, English. A person who
turned email off SHALL get no mail, also for a mail queued before.
Administrators SHALL read what the deployer set up (`GET
/notification-channels`, no secret) and send a test mail to themselves.

#### Scenario: AC7 email turned off

- **WHEN** a person turns off the other notifications
- **THEN** a new line of a trigger gives them no mail

#### Scenario: AC8 French

- **WHEN** a person chooses French
- **THEN** their mails are in French
