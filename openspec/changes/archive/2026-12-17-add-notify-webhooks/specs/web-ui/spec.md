# Delta for web-ui

## ADDED Requirements

### Requirement: The page Webhooks

The page "Webhooks" (`/webhooks`, Administration area, group System, and
the Administration group of the work navigation for an administrator) SHALL
list the webhooks with their host only (never the path of the address),
their events and organization, their state in words and their waiting and
failed deliveries. Its form "Add a webhook" SHALL also make the trigger
(event types and organization) and SHALL show the message of the server
when the address is refused. "Deliveries" SHALL show the last deliveries
with their state, attempts and last answer in words; "Send a test" SHALL
queue a test call; "Retry" SHALL queue a failed delivery again. The page
SHALL load on first use.

#### Scenario: AC5 an administrator adds and tests a webhook

- **WHEN** an administrator adds a webhook on an allowed host and sends a
  test, and the worker sends it
- **THEN** the list shows the host without the path, and the deliveries
  show the test as sent
