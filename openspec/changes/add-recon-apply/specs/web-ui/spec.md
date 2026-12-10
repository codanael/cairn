# Delta for web-ui

## ADDED Requirements

### Requirement: Approve and cancel runs

The runs of a source on the Sources page SHALL show why a run waits and how many batches are applied. A person who
may manage the runs of the source SHALL see an Approve button on a planned run (only an administrator for the first
run of a source) and a Cancel button, with a confirmation, on a run that is not ended. The page SHALL stay loaded on
first use.

#### Scenario: An administrator approves the first run

- **WHEN** an administrator opens the runs of a new source and presses "Approve" on its first run
- **THEN** the page says the run is approved and the run shows its new state

#### Scenario: A person cancels a run that waits for review

- **WHEN** a person presses "Cancel" on a run that waits for review and confirms
- **THEN** the run shows the state `cancelled`
