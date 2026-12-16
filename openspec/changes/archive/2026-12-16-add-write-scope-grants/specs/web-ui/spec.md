# Delta for web-ui

## ADDED Requirements

### Requirement: Access by organization

An "Access" page SHALL list the grants (who, kind, organization, level), the overseers with the organizations they
oversee, whether the check is on, and the recent changes. Administrators SHALL give access to a person, a team or a
machine client, change a level, remove a grant and turn the check on or off; others SHALL read only. A change of
level and a removal SHALL each ask for a confirmation in a form of its own, with its own reason and ticket; when a
change of level is cancelled or refused, the page SHALL show the stored level again. The person page
SHALL say "Overseer of" with the organizations the person oversees.

#### Scenario: AC7 admin page

- **WHEN** an administrator opens the Access page, chooses Overseer for Una on Demo Finance and confirms it with a
  reason
- **THEN** the overseers list Otto with "Demo Commerce, Demo Finance" and then Una; the recent changes show
  "Write → Overseer" with the reason; the change set is from `ada`, origin `ui`

### Requirement: CI screens follow the write scope

With sign-in on and the check on, the CI form SHALL offer only the organizations the user may write, chosen at first
when the user has one write grant, and SHALL ask "Choose an organization." otherwise. The CI page SHALL hide Edit,
Delete and the relationship actions on items of organizations the user may not write, and the edit form SHALL lead
back to the item page. The list SHALL hide "New configuration item" and the CSV import from users who write nowhere.
When the scope cannot be read, the screens SHALL show the actions and let the API decide.

#### Scenario: AC7 unit user and overseer

- **WHEN** a unit user of Demo Finance opens an item of Demo Commerce and one of Demo Finance, and creates an item;
  an overseer of both creates an item without choosing, then chooses Demo Commerce
- **THEN** only the Finance item has Edit; the form offers Demo Finance only, chosen; the overseer is asked to choose,
  then the item belongs to Demo Commerce
