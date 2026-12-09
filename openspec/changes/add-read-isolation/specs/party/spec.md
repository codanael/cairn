# Delta for party

## ADDED Requirements

### Requirement: Parties follow the read scope

When read isolation is on, a scoped caller SHALL see an organization when it is in their read scope or under an
organization their grants cover; a team or a person when its organization is in their read scope; a person of no
organization; their own person and teams. A membership SHALL be visible when its team and its person are, and a
version of the history when every party it is about is and the organizations it belonged to when it was written are
in the read scope (the caller's own versions always); the version that moved a party in from a hidden organization
SHALL show no old values. An organization whose parent is hidden SHALL be a root of the
tree, a hidden parent or manager SHALL be null, and the ids of hidden parties SHALL be null in the history.

#### Scenario: AC1 the leak suite covers the parties

- **WHEN** a product owner of unit A reads the tree, the lists, the details and the history of people, teams and
  organizations, also with the ids of unit B
- **THEN** no name or id of unit B or of the parent organization appears, and the parties of unit B answer 404

#### Scenario: AC2 party history after a move

- **WHEN** an administrator moves a person of unit B to unit A, and an importer of unit A reads their history
- **THEN** the versions written while the person belonged to unit B, and their memberships of that time, are not
  listed, and the move shows no old values

### Requirement: Organizations are managed by administrators

While the check of writes is on, only an administrator SHALL create, change or delete an organization (CMD03, 403):
a move in the tree changes the scope of grants. A duplicate account or directory id of a person SHALL answer 409
without the value.

#### Scenario: AC3 an importer moves an organization

- **WHEN** an importer of unit A moves the shared organization under their own, detaches their own to the root,
  renames it (to a name taken elsewhere or to a free one) or creates an organization
- **THEN** each answer is 403 with the same message, nothing changes, and an administrator can do all of it
