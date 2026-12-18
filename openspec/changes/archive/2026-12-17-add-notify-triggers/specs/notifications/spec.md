# Delta for notifications

## MODIFIED Requirements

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

## ADDED Requirements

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
