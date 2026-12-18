# Delta for web-ui

## ADDED Requirements

### Requirement: The bell and the page Notifications

The top bar SHALL show a bell with the count of unread notifications of
the person signed in, and nothing when there is no person of Cairn for the
sign-in or sign-in is off. It SHALL ask for the count every minute while
the tab is visible. Its panel SHALL show the latest lines, "Mark all as
read" and a link to the page "Notifications" (`/notifications`), which
lists the lines with "Only the unread ones". The bell SHALL load after the
first download, and its panel and page on first use. The form of a trigger
SHALL choose "Call a webhook" or "Notify people in Cairn", with contact
roles, people and teams.

#### Scenario: AC5 the owner reads a line

- **WHEN** the owner of a retired item signs in
- **THEN** the bell says 1 unread, the panel says the item is now retired,
  and "Mark all as read" makes it 0

#### Scenario: AC9 the sentence of a moved item

- **WHEN** a line says an item was moved (`ci.moved`, a line of the new
  organization)
- **THEN** it reads "was moved to" and the name of that organization
  ("was moved here" when the organization no longer exists); a line of the
  old organization (`ci.moved_out`) reads "was moved to another
  organization"
