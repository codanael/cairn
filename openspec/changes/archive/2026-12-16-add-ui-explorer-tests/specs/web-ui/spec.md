# Delta for web-ui

## ADDED Requirements

### Requirement: The UI gives no surprises

While a person uses the UI, it SHALL NOT log a console error or throw an
uncaught script exception; the server SHALL NOT answer with a 5xx status;
every page SHALL have a non-empty title; the UI SHALL NOT show a broken
image or an internal object dump (`[object Object]`).

#### Scenario: AC1 a seeded walk of the demo estate

- **WHEN** a seeded, weighted random walk opens pages of the demo estate,
  follows same-origin links, searches and presses the visible buttons
- **THEN** none of these surprises is logged at any step, and the walk's
  recorded trace names the step where a surprise appears

#### Scenario: AC2 the same seed replays the same walk

- **WHEN** the walk runs twice over the read-only actions with the same seed
- **THEN** it performs the same actions in the same order
