# Copy an item

## Why

Roadmap phase 6, item 6.7, part 3 (design phase 6, section 3.6, step 15).
People add many items that look alike: a new server next to one that
exists, a second instance of an application. Today they type every field
again. A copy starts from an item that exists and leaves out what must be
new.

## What changes

- Migration 0070: `cmdb.copy_ci(item, name, organization, relationship
  types, contacts, attributes)` and `party.copy_ci_contacts(from, to)`, which the party
  module publishes for the cmdb module. Both SECURITY INVOKER: the
  triggers and the policies check every write as for a normal create. No
  table, no policy, no SECURITY DEFINER function.
- API: `POST /cis/{ci_id}/copy`, one statement. Without
  `X-Change-Reason`, the reason of the change set is
  `Copy of item <id>`; the UI sends `Copy of <name>`.
- UI: the action "Copy" on the item page opens the lazy page "Copy"
  (`/cis/{id}/copy`): name, organization, a new value for each required
  attribute that must be unique, and "Also copy" the contacts (for those
  who may change items of the class) and the relationships of each type
  the copy can take. "Copy" makes the copy
  at once and opens its edit form.

## What is copied (the rule)

| Copied | Not copied |
|---|---|
| Class, attributes, business criticality, product model, operating system model | Identifiers (serial numbers, host names, MAC addresses...): they must be unique |
| Organization: the one chosen, else the one of the item | Attributes a uniqueness rule of the class covers, unless the call gives a new value (`attrs`; the answer names the others) |
| On request: the contacts | Contacts of an inactive person or team, or with a retired role |
| On request: the relationships of chosen types in which the item is the source; both directions for a symmetric type, each kept in its direction (the copy takes the place of the item) | Relationships that point to the item (what runs on it, what depends on it); a place in a rack (`position_u`, `height_units`) |
| | Claims of the sources, software lists, exposures, linked records, `last_seen_at`, history |

The name is the one given; the lifecycle is `planned`.

## Out of scope

- Templates (step 16) and "Save as template".
- Copying many items at once.
