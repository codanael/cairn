# Delta for web-ui

## ADDED Requirements

### Requirement: The page Notification settings

The page "Notification settings" (`/notification-settings`) SHALL let the
person signed in choose their emails and their language, and SHALL say
"Email is not set up" when the deployer set no mail server. For an
administrator it SHALL show the channels the deployer set up and offer a
test mail when email is set up. It SHALL be in the Administration area
and reached from the bell panel and the page "Notifications". It SHALL
load on first use.

#### Scenario: AC9 a reader saves her settings

- **WHEN** a reader opens the page from the bell, turns off the other
  notifications, chooses French and saves
- **THEN** the page says "Email is not set up" (no mail server), and her
  choice is kept after a reload
