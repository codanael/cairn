# Delta for web-ui

## ADDED Requirements

### Requirement: Units on the page of a rack

The page of a rack SHALL have a "Units" section: how many units are taken out of the height, and a table of the units
from the top, each with the item that takes it (a link over the units it takes) or an empty mark, and the items in the
rack with no position. It SHALL follow the relationships of the page after a change. Without a height, it SHALL say
that the height is not recorded.

#### Scenario: AC5 units

- **WHEN** a user opens a 12-unit rack with a server in units 3-4 and a PDU with no position, follows the server, then
  places a switch in unit 4 and then in unit 7 from its page
- **THEN** the rack shows "2 of 12 units taken", 12 rows from 12 down, the server over 2 units and the PDU below; the
  server shows its location path; unit 4 is refused with the name of the server; the rack then shows the switch in
  unit 7 and "3 of 12 units taken"
