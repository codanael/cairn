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
items or relationships, no index on a history table. Until triggers exist,
a pass SHALL keep only the change sets whose origin is in the setting
`collect_origins` (default: every origin but `sync`); the flag of every
change set SHALL be cleared. The setting `collect_origins` SHALL accept
only origins of a change set (`ui`, `api`, `csv`, `sync`, `job`), and
`event_days` only a whole number from 1 to 3650.

#### Scenario: AC3 a write of 2,000 items

- **WHEN** 2,000 items are updated in one statement on the large seed
- **THEN** it costs the same with and without migration 0082 (at most 30 %
  and 1 second more)

#### Scenario: AC4 a sync run makes no event by default

- **WHEN** a change set of origin `sync` writes an item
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
