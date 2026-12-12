# Delta for web-ui

## ADDED Requirements

### Requirement: Home for the Security profile

Home SHALL show to a person with the role `rssi` or `risk-manager`,
before the other blocks: the line of the feeds, the counts of the
Vulnerabilities page as tiles, the business services at risk, and the
open exposures over time, and a "Print" button. It SHALL use existing
APIs only. Each block SHALL be its own request, show its own error, and
say the next step when it is empty. Other profiles SHALL not show them.

#### Scenario: AC1 the numbers equal the Vulnerabilities page

- **WHEN** the person opens a tile
- **THEN** the Vulnerabilities page opens with the filter of the tile,
  and shows the same number

#### Scenario: AC2 a late feed shows the banner

- **WHEN** a feed that is on is late (no successful import for 48 hours)
  or its last import failed
- **THEN** a warning Banner names the feed and why, with a link to the
  Feeds page; when every feed is fresh only the line of the dates shows

#### Scenario: AC3 business services at risk

- **WHEN** the most urgent vulnerabilities reach business services
- **THEN** a table with a caption lists each service once, the most
  critical first, with its criticality in words and its most urgent
  vulnerability, each a link

#### Scenario: AC4 print

- **WHEN** the person prints Home
- **THEN** the tiles, the services and the line of the feeds print,
  with the line of who printed it and when, without the controls, the
  navigation or the top bar

#### Scenario: AC5 empty states

- **WHEN** no vulnerability is open, no service is at risk, or no feed
  is on
- **THEN** the block says so with one link to the page where to look
