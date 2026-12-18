# Delta for web-ui

## ADDED Requirements

### Requirement: The page Triggers

The page "Triggers" (`/triggers`, Administration area, group System, and
the Administration group of the work navigation for an administrator) SHALL
list the triggers with their events, origins, organization, class, whether
they have conditions, their webhook and their state in words ("Needs a fix"
with the reason). Its form "Add a trigger" (and "Change") SHALL choose the
event types, the origins, the organization, the class, the conditions with
the condition builder of the search screen, and the webhook, and SHALL put
the messages of the engine on the conditions. The page SHALL load on first
use. The page "Webhooks" SHALL link to it.

#### Scenario: AC5 an administrator adds a trigger with a condition

- **WHEN** an administrator adds a trigger for new applications of high
  criticality, and a high and a low application are added
- **THEN** only the high one is delivered, and a trigger that needs a fix
  says why
