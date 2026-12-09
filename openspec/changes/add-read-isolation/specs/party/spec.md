# Delta for party

## ADDED Requirements

### Requirement: Parties follow the read scope

When read isolation is on, a scoped caller SHALL see an organization when it is in their read scope or under an
organization their grants cover; a team or a person when its organization is in their read scope; a person of no
organization; their own person and teams. A membership SHALL be visible when its team and its person are, and a
version of the history when every party it is about is. An organization whose parent is hidden SHALL be a root of the
tree, a hidden parent or manager SHALL be null, and the ids of hidden parties SHALL be null in the history.

#### Scenario: AC1 the leak suite covers the parties

- **WHEN** a product owner of unit A reads the tree, the lists, the details and the history of people, teams and
  organizations, also with the ids of unit B
- **THEN** no name or id of unit B or of the parent organization appears, and the parties of unit B answer 404
