# Delta for notifications

## ADDED Requirements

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
