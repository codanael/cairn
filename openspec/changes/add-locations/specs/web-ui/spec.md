# Delta for web-ui

## ADDED Requirements

### Requirement: Locations page and location of an item

The main navigation SHALL have a Locations entry. The Locations page SHALL show the places as a tree view (WAI-ARIA
tree, keyboard included), each with its class and its number of items, linked to its page. The item page SHALL show
the location path of the item ("Site > Building > Room"), each place linked to its page, and update it after a
relationship is added or removed.

#### Scenario: AC6 tree

- **WHEN** a user opens Locations and opens a building with the keyboard
- **THEN** the places in it are shown with their class, and a room shows its number of items

#### Scenario: AC7 location of an item

- **WHEN** a user opens a server located in a room, then links a new VM to that room
- **THEN** the server page shows the full path with links, and the VM page shows its path after the link is added
