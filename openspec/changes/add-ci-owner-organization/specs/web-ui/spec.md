# Delta for web-ui

## ADDED Requirements

### Requirement: Owner organization on CI screens

The CI form SHALL offer the active organizations, indented as a tree, to choose the owner; when creating, a first
choice "The default organization" SHALL leave the default to the API; when editing, the current owner SHALL be
chosen and SHALL be sent only when it changed. The CI page SHALL show the organization as a link to its page. The
list SHALL have an Organization column and filter (with "Include sub-organizations", on by default) when more than
one active organization exists; the filter SHALL be kept in the address. A filter set in the address SHALL always be
shown, even with one organization or for an organization that is not in the list (inactive or unknown).

#### Scenario: AC8 create and filter

- **WHEN** a user creates an item in Demo Health, then filters the list by Demo Finance, then by Demo IT with and
  without its sub-organizations
- **THEN** the item page links to Demo Health; the Finance list shows its items only, with the organization column;
  Demo IT with sub-organizations shows the shared infrastructure, and without them says no items match
