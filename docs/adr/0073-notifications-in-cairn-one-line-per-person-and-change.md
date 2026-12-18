# ADR 0073: Notifications in Cairn, one line per person and change

- Status: accepted
- Date: 2026-12-17

## Context

Roadmap item 7.3 (first part): people must learn in Cairn that something
happened to their items, for example "my application was retired", without
a webhook. Steps 4 to 6 (ADRs 0070 to 0072) made events, triggers and
webhooks. ADR 0072 left the action of a trigger as `webhook` and planned a
column for recipients. A line must never show an item to a person who may
not read it, and a bulk change of 500 items must not make 500 lines.

## Decision

- **A trigger has an action**: `webhook` (as before) or `notify`
  (migration 0085). A `notify` trigger has `recipients` (JSON: people,
  teams and contact roles of the item, at least one) and no webhook. Any
  trigger may also have `lifecycle_to`: for `ci.lifecycle_changed`, only
  the changes to these states.
- **Recipients are resolved by the worker** in `notify.tell`, in the
  transaction of the pass: the people named, the active members of the
  teams named (`party.people_of`), and the contacts of the item with the
  roles named (`party.ci_contact_info`; a team contact gives its members).
  Both functions are published by the module party.
- **Only people who may read get a line.** The worker has no token, so
  `notify.person_reads(person, org)` says it the way the read policies do:
  an active person with a sign-in (`keycloak_subject`), and, when read
  isolation is on, an organization that is shared for reading or covered by
  the grants of the person. An administrator with no grant gets nothing
  when read isolation is on.
- **One line per person, trigger, change set and organization**
  (`notify.notification`, unique index), with `item_count` and `params`
  (codes and names only: the item, the types, the actor, the lifecycle
  states; at most 8 kB). A bulk change of 500 items is one line "500 items
  are now retired".
- **A person reads only their own lines**: the policy `notification_own`
  (`person_id = any(rights.caller_parties())` and the organization still
  readable, `rights.read_orgs()`), so a person who loses access loses the
  old lines too. The only column a caller may update is `read_at`. A reader
  may mark lines read: the mark `x-cairn-own-notifications` lets the roles
  that only read call `POST /notifications/read`.
- **The seeded trigger "my items"** (off) tells the owners and support
  contacts of an item when it is deleted, moved or retired. For a move it
  listens to `ci.moved` (an event of the new organization) and
  `ci.moved_out` (of the old one), so each contact gets the line of the
  organization they may read.
- **Read lines go after 90 days** (setting `notification_days`), in the
  cleanup job of events.
- **The bell** is loaded by the top bar in a `@defer (on idle)` block, only
  after a sign-in, and asks `GET /notifications/unread-count` every minute
  while the tab is visible. Its panel and the page "Notifications" load on
  first use; the first download grows by about 1 kB.

## Consequences

- People get the news of their items in Cairn with no webhook and no mail
  server; mail comes in a later step.
- A person with no sign-in (no `keycloak_subject`) gets no line; nor does a
  user with no person in Cairn, who sees no bell.
- Grants are read at the pass: a person who gets a grant later does not get
  the older lines.
- Undo: drop `notify.notification`, the columns `recipients` and
  `lifecycle_to`, the seeded trigger and the setting `notification_days`,
  and create again the functions of migration 0084 named in migration 0085.
