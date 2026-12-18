# notifications Specification

## Purpose

Events, later triggers, webhooks and notifications (module `notify`, ADR 0070): what happened in Cairn, with the organization it belongs to, so that each unit gets only its own.

## Requirements

### Requirement: Events from change sets

Cairn SHALL make an event for each fact of a committed change set, read
from history by the job worker, never written by a request:
`ci.created`, `ci.updated` (with the codes of the changed fields),
`ci.lifecycle_changed` (from, to), `ci.moved` and `ci.moved_out`,
`ci.deleted`, `ci.restored`, `rel.created`, `rel.deleted`, `note.added`,
`attachment.added`, `link.added` and `ticket.linked`. Each event SHALL
carry the organization of the item at that version (the source of a
relationship; the item of a note, a file, a web link or a ticket link),
the actor, the origin and the change set. A move SHALL give `ci.moved` to
the new organization and `ci.moved_out`, with the old name only, to the
old one. The hard delete of an item already deleted SHALL give no second
`ci.deleted`. A relationship between two organizations SHALL give no id of
the other end. A change set SHALL be collected once: one that commits late is
collected by a later pass, and two collectors at once SHALL make no
double. The events SHALL be kept 30 days (job `notify.cleanup`).

#### Scenario: AC1 each change gives its event

- **WHEN** an item is created, changed, has its lifecycle changed, is
  moved to another unit, deleted and restored, and gets a relationship, a
  note, a web link, a file and a ticket link
- **THEN** one pass of the collector makes each event, with the
  organization of the item at that version

#### Scenario: AC2 no change set is lost or read twice

- **WHEN** two change sets commit in the other order of their start, or
  two collectors run at once
- **THEN** both change sets are collected, and each event exists once

### Requirement: No cost on writes, and a volume guard

The write path of the module cmdb SHALL NOT get slower: no trigger on
items or relationships, no index on a history table. A pass SHALL read only
the change sets whose origin at least one enabled trigger listens to, and
SHALL keep an event only when one enabled trigger listens to its type from
its origin; with no enabled trigger it SHALL make no event. The flag of
every change set SHALL be cleared. The setting `event_days` SHALL accept
only a whole number from 1 to 3650.

#### Scenario: AC3 a write of 2,000 items

- **WHEN** 2,000 items are updated in one statement on the large seed
- **THEN** it costs the same with and without migration 0082 (at most 30 %
  and 1 second more)

#### Scenario: AC4 a sync run makes no event by default

- **WHEN** a change set of origin `sync` writes an item and no enabled
  trigger listens to `sync`
- **THEN** the pass clears its flag and makes no event

### Requirement: The list of events, as the caller

`GET /events` SHALL list the events the caller reads, newest first, with
the filters `type` (several), `organization`, `ci_id`, and pages (`limit`
up to 200, `offset`, `more`). With read isolation on, a caller SHALL read
only the events of the organizations they read (policy `org_id = any
(rights.read_orgs())`); with it off, every event, as every item.

#### Scenario: AC5 a reader of unit B never sees an event of unit A

- **WHEN** a writer of unit A writes items, a note and a link, and a
  reader or a writer of unit B lists the events with any filter
- **THEN** no answer names anything of unit A, and unit B sees an item that
  left it under its old name only

### Requirement: Webhooks go only where the deployer allows

A webhook SHALL have an https address whose host is in
`CAIRN_WEBHOOK_ALLOWED_HOSTS` (names, suffixes, networks; empty: webhooks
are off), on port 443 or 8443 (or `CAIRN_WEBHOOK_ALLOWED_PORTS`), with no
user name. Cairn SHALL always refuse loopback, link-local (with
169.254.169.254 and fe80::/10), unspecified, multicast and reserved
addresses, IPv4 addresses hidden in IPv6, IP addresses in an unusual form,
the hosts of the database (in every form of `CAIRN_DATABASE_URL`, and
their addresses also when hidden in IPv6) and the networks of
`CAIRN_WEBHOOK_DENIED_NETS`, also when allowed. When a host name of the
database does not resolve, no call SHALL go out (error `database_dns`,
retried). The address SHALL be checked when it is saved (422, a
plain message without its path) and at every call; the name SHALL be
resolved once, every address checked, and the connection made to a checked
address with the name kept for TLS. No redirect SHALL be followed and no
proxy used; TLS SHALL be checked with the system authorities and
`CAIRN_CA_BUNDLE`. A call SHALL end within 10 seconds in all, whatever the
number of addresses and however slowly the server sends.

#### Scenario: AC1 refused addresses

- **WHEN** a webhook names a host not in the list, plain http, loopback,
  169.254.169.254, or an allowed name that resolves to a refused address,
  or the receiver answers with a redirect
- **THEN** it is refused on save or at the call, and the redirect is not
  followed

### Requirement: Signed calls with thin events, at least once

Only the job worker SHALL call a webhook. A call SHALL be a POST of
`{"events": [...]}` with no attribute value, signed as the Standard
Webhooks specification (`webhook-id` = the delivery id, `webhook-timestamp`,
`webhook-signature` `v1,<base64 HMAC-SHA256 of id.timestamp.body>`, one
signature per secret while a previous secret is set). A secret SHALL be read
by name and have the form `whsec_<base64>`; a missing or bad secret SHALL be
a clear error that names it and holds no secret. A trigger SHALL get only the
events of its organization and of the organizations under it. A delivery
SHALL be sent once by two senders at once. A 2xx answer SHALL be a success;
a 410 SHALL turn the webhook off at once; any other outcome SHALL be retried
after 1 min, 5 min, 30 min, 2 h, 6 h, 12 h and 24 h, then fail; a webhook
that fails for 3 days SHALL be turned off. "Retry" SHALL queue a failed
delivery again. No URL path, body or secret SHALL be in a log or a span.
A run of the sender SHALL take only the calls that fit before its deadline
and give back those it did not call, so that it never calls a delivery
after its lease has ended.

#### Scenario: AC2 a signed call reaches the receiver

- **WHEN** an item of unit A is created and a trigger of unit A calls a
  local HTTPS server
- **THEN** the server gets one call whose signature checks with the secret,
  and no event of unit B

#### Scenario: AC3 retries and turning off

- **WHEN** the receiver answers 500, then 410
- **THEN** the delivery is tried again at the planned times, and the 410
  turns the webhook off

### Requirement: Webhooks and triggers for administrators only

Only an administrator (or every caller with sign-in off) SHALL read and
change webhooks, triggers and deliveries; other roles SHALL get 403 and
read no row. Every change SHALL be kept in `notify.history` with its actor.

#### Scenario: AC4 a product owner reads nothing

- **WHEN** a product owner lists the webhooks or the triggers
- **THEN** the answer is 403

### Requirement: Triggers with origins, a class and a condition

A trigger SHALL have event types, origins (default: every origin but
`sync`), an organization (with its subtree; none: every organization), a
class (with its subclasses; none: every class) and a condition (a `where`
of the filter engine; none: every item). An event SHALL reach a trigger
only when its type, its origin, its organization and the class of its item
fit; when the trigger has a condition, its item SHALL also fit it as it is
at the pass, except for `ci.deleted`, which is tested on its type, origin,
organization and class only. A condition or a class that does not fit the
model SHALL be refused on save (422). Every change SHALL be a version in
`notify.history` with its actor.

#### Scenario: AC1 scope of unit A

- **WHEN** a trigger of unit A and events of unit A, unit B and a shared
  organization outside A are matched
- **THEN** the trigger gets only the events of unit A

#### Scenario: AC2 a condition

- **WHEN** a trigger has the condition "criticality is high"
- **THEN** it gets only the events of items of high criticality, and the
  delete of an item of any criticality

### Requirement: A trigger that needs a fix is skipped

When the class or the condition of a trigger no longer fits the model, the
pass SHALL set the trigger to `needs_fix` with a plain message, SHALL skip
it, and SHALL go on with the other triggers. A pass that finds it right
again, or a save of its class or condition, SHALL set it back to `ok`.

#### Scenario: AC3 an attribute is removed

- **WHEN** the attribute of the condition of a trigger is removed and an
  event comes
- **THEN** the trigger needs a fix, says why, gets no delivery, and the
  other triggers get theirs

### Requirement: Matching in one pass, in deliveries of 100

The events of a pass SHALL be matched with one statement for every
trigger, plus one statement per trigger with a condition, in the
transaction that inserts them. A delivery SHALL hold at most 100 events of
one trigger and one organization.

#### Scenario: AC4 10,000 events and 20 triggers

- **WHEN** one pass makes 10,000 events and 20 triggers listen
- **THEN** it matches them within the limit of the scale group, with plans
  under `jit_above_cost`

### Requirement: Triggers that notify people in Cairn

A trigger SHALL have an action: `webhook` (with a webhook) or `notify`
(with recipients: people, teams and contact roles of the item, at least
one). A trigger MAY have `lifecycle_to`: for `ci.lifecycle_changed`, only
the changes to these states. A pass SHALL write, for a `notify` trigger,
one line per person, trigger, change set and organization, with the count
of its items, and only names and codes in it. A team SHALL give one line
per active member. A person SHALL get a line only when they are active,
have a sign-in, and may read the organization (read isolation on: it is
shared for reading or covered by their grants). The seeded trigger "my
items" (off) SHALL tell the owners of an item when it is deleted, moved or
retired. Read lines SHALL go after `notification_days` (default 90).

#### Scenario: AC1 the owner of a retired item

- **WHEN** "my items" is on and an item whose owner is a person is retired
- **THEN** the owner gets one line, and a change to another state gives none

#### Scenario: AC2 a bulk change

- **WHEN** a team is the recipient and 500 items are changed in one change
  set
- **THEN** each member gets one line with the count 500

#### Scenario: AC3 no grant

- **WHEN** read isolation is on and a recipient has no grant on the
  organization
- **THEN** that recipient gets no line

#### Scenario: AC6 an item moved to another organization

- **WHEN** "my items" is on and an item is moved from one organization to
  another
- **THEN** an owner who reads only the old organization gets the line
  "moved to another organization" (`ci.moved_out`), and an owner who reads
  the new organization gets the line "moved to" it (`ci.moved`)

#### Scenario: AC7 a recipient who is no longer active

- **WHEN** a person of the recipients of a trigger is no longer active
- **THEN** a change that keeps the recipients, such as turning the trigger
  off, is still saved; only new or changed recipients are checked again

#### Scenario: AC8 recipients for a webhook

- **WHEN** a change gives recipients to a trigger that is or stays
  `webhook`
- **THEN** it is refused with 422 and a clear message, not dropped

### Requirement: A person reads only their own notifications

`GET /notifications` SHALL give the lines of the caller only, newest
first, of the organizations they may still read, with the count of the
unread ones. `GET /notifications/unread-count` SHALL say whether the caller
is a person of Cairn and how many lines are unread. `POST
/notifications/read` SHALL mark some lines (ids) or all of them as read,
for every role that may read.

#### Scenario: AC4 another person's line

- **WHEN** a person asks for or marks the line of another person
- **THEN** they see nothing and mark nothing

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

### Requirement: Notifications of mentions

The event `note.added` SHALL carry the ids of the people the note
mentions; `GET /events` SHALL NOT show them. A pass of the collector SHALL
read the notes with mentions of every change set it takes, also when no
trigger listens to `note.added` or to the origin of the change, and SHALL
write one line of kind `mention` per note and mentioned person who may
read the organization of the item, but none to the author of the note and
none for a note removed before the pass. The line SHALL name the note
(`note_id`), the author and the item. The mail of the line SHALL follow
the setting `email_mentions`, and SHALL link to the note.

#### Scenario: AC4 one line with a link to the note, no trigger needed

- **WHEN** no trigger is on and a note mentions `@jdoe` twice
- **THEN** one pass writes one line of kind `mention` for jdoe, with the
  id of the note; a second pass over the same change writes none

#### Scenario: AC5 who is not told

- **WHEN** a note mentions a person with no grant on the organization of
  the item (read isolation on), and its author
- **THEN** neither gets a line

#### Scenario: AC6 the mail follows email_mentions

- **WHEN** jdoe is mentioned with the email channel on, then again after
  he turns `email_mentions` off
- **THEN** the first pass queues one mail for him and the second none

### Requirement: Alerts before a date

An administrator SHALL be able to set alerts that tell people, every
night, about the items whose date (the end of support, or an attribute of
type date) is within a number of days chosen from 0 to 3,650, at most ten
thresholds. An alert SHALL fire once for an item, a date and a threshold,
also after a retry or a restart; a changed date SHALL fire again; a past
date SHALL NOT fire. Only the smallest threshold reached SHALL fire. A
person SHALL get a line only for an organization they may read, and one
line for one night of an alert and an organization, with the count of
items; a line that grows SHALL be unread and mailed again. Two runs of one
alert at once SHALL not both fire: the second SHALL skip. An alert whose
scope no longer fits the model SHALL say "needs a fix" and be skipped, and
the others SHALL go on. The preview SHALL count
the items the caller may read and write nothing.

#### Scenario: AC1 the threshold fires once

- **WHEN** an item has 25 days left, with the thresholds 90, 30 and 7, and
  the alert runs twice
- **THEN** one alert for the 30 days exists

#### Scenario: AC2 a changed date

- **WHEN** the date of an item that fired changes to a later one that is
  within a threshold
- **THEN** the alert fires again

#### Scenario: AC3 tenancy

- **WHEN** a recipient may not read the organization of an item
- **THEN** that person gets no line for it

#### Scenario: AC4 one line a night

- **WHEN** 300 items of one organization fire in one night
- **THEN** each recipient gets one line with the count 300
