# Delta for web-ui

## ADDED Requirements

### Requirement: Organizations tree

The UI SHALL have an "Organizations" page with the organizations as a tree view (WAI-ARIA tree): the roots open at
first; a branch opens and closes with a click or the arrow keys; Up, Down, Home and End move between the
organizations shown; Enter opens the organization; one organization is in the tab order. A choice SHALL show inactive
organizations too. Each row SHALL show the number of active teams and people.

#### Scenario: AC9 keyboard

- **WHEN** a risk manager opens Organizations, presses End, Right, Right and Enter
- **THEN** the last root child opens, the focus moves to its first sub-organization, and its page opens with its
  parents, teams and no write actions

### Requirement: Team and person pages

The UI SHALL have Teams and People pages (search by name, organization filter from a link, inactive on request,
paging), detail pages for an organization, a team and a person with their history, and forms to create and edit
them. The team page SHALL add a member found by name, as member or lead, change the role and remove a member. Write
actions and forms SHALL be shown to `admin` and `importer` only (and to everyone with sign-in off); typing the
address of a form without that right SHALL lead to the Organizations page. A 409 SHALL say whether someone else
changed the item or the name or account is taken.

#### Scenario: AC10 admin and product owner

- **WHEN** an admin creates a sub-organization, a team in it and a person with a manager, adds the person to the team
  as lead, then deactivates the person; and a product owner opens a person and a team
- **THEN** the admin sees each new page, the member as lead, "Added to a team" in the history by the admin, and the
  person again with "Show inactive"; the product owner sees no Edit, no buttons and no member form
