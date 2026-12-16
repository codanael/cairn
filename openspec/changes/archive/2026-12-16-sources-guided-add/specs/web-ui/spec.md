# Delta for web-ui

## ADDED Requirements

### Requirement: The Sources list says when each source runs

The Sources list SHALL show for each source its name, kind, last run,
state and next run. The next run of a connector source SHALL come from
its schedule (its time, or that the schedule is off); for a push source
it SHALL say that its client sends, and for a file source that a person
imports a file.

#### Scenario: AC1 the next run of a connector

- **WHEN** a connector source has a schedule that is on
- **THEN** its row of the Sources list shows the next run of the schedule

### Requirement: The source form in groups

The source form SHALL show a basic part first (name, connector, owner
organization, and on the edit form of a connector source its schedule),
then the folded groups "Safety stop", "Missing records" and "Roles of its
runs". Each group SHALL show its defaults and one line of help while it is
folded, and SHALL be open when it holds a value that is not the default
or a field with an error.

#### Scenario: AC2 defaults folded, a value open

- **WHEN** an administrator opens the form of a new source
- **THEN** the three groups are folded and each says its defaults
- **AND** once a limit of the safety stop is changed and saved, the edit
  form opens with "Safety stop" open and says that it changed

### Requirement: Add a source through its steps

"Add a source" SHALL run through the Steps Source, Mapping, Test run and
Schedule, each page with the Steps line and a "Next" link to the step
after. The step Test run SHALL start the first run of a connector source
with the APIs of before (its schedule, turned off, run once), SHALL show
the plan of the latest run and let an administrator approve it, and SHALL
say who starts the run of a push or file source. The step Schedule SHALL
save the schedule of a connector source and turn it on.

#### Scenario: AC3 a connector source end to end

- **WHEN** an administrator adds a connector source, saves a mapping,
  starts the test run, approves it and saves a schedule
- **THEN** the run is done and its items exist, the schedule is on with
  the time given, and the Sources list shows the run and the next run

### Requirement: One entry Import

The navigation and "More" of the item list SHALL have one entry "Import"
whose first step asks what the file is: "A file with our column names"
SHALL open the import of `/import`, and "A file with other columns" SHALL
open the import with a column mapping of `/import/file`. The old
addresses SHALL keep working, with "Import" current in the navigation.

#### Scenario: AC4 both imports from the one entry

- **WHEN** a writer follows "Import" and chooses either kind of file
- **THEN** the matching import opens, and the old addresses open the same
  pages

### Requirement: A short text on the pages that teams rarely change

Identification rules and Which source wins SHALL start with a short text:
what the page decides, an example, and "Most teams never change this."

#### Scenario: AC5 the text on top

- **WHEN** a person opens Identification rules or Which source wins
- **THEN** the page starts with what it decides, an example and "Most
  teams never change this."

## MODIFIED Requirements

### Requirement: "More" on the item list

The item list SHALL show "New configuration item" as its primary action and
put "Import" and "Deleted items" in a menu "More", for the person who may
use them. "Import" SHALL open the first step of the import, which asks
what the file is. "Search in" SHALL be folded under "Search options", open
when "Everywhere" is chosen.

#### Scenario: AC4 More by keyboard

- **WHEN** a person puts the focus on "More" and presses Enter
- **THEN** the menu opens on "Import"; Down goes to the next action;
  Escape closes it and the focus goes back to "More"; Enter on an action
  opens its page
- **AND** a risk-manager gets no "More"
