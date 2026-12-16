# Delta for web-ui

## ADDED Requirements

### Requirement: Members on the page of a group

The page of a CI group SHALL have a "Members" section: the number of members, and a table with a row per class (the
largest class first) with its count and links to its members sorted by name. It SHALL follow the relationships of the
page after a change. An empty group SHALL say that it has no members yet.

#### Scenario: AC6 members

- **WHEN** a user opens a group with two VMs, follows a VM, then puts a third VM in the group from its page
- **THEN** the group shows "2 members" and one row "Virtual machine"; the VM shows the group under "is in group"; the
  group then shows "3 members" with the third VM
