# Delta for web-ui

## ADDED Requirements

### Requirement: The organization scope of the top bar

The top bar SHALL show the button "Organizations" only to a person who
reads more than one organization, shared ones not counted. Its panel SHALL
list these organizations as tick boxes with "All my organizations" first,
SHALL say "Shared IT is always shown" with the names of the shared
organizations, and SHALL change nothing until "Show …".

#### Scenario: AC5 the control for one organization or several

- **WHEN** a person of one unit signs in
- **THEN** the top bar has no button "Organizations"
- **AND** an overseer of two units sees it, with "All organizations"

#### Scenario: AC6 a scope narrows the lists and keeps the shared IT

- **WHEN** the overseer keeps only Demo Finance and follows "Show 1
  organization"
- **THEN** the item list shows the items of Demo Finance and of the shared
  infrastructure, and not those of Demo Commerce

### Requirement: The scope is kept in the address

The chosen scope SHALL be kept in the address as `?org=<id>,<id>`, and every
internal address without `org` SHALL carry it (the links of a page, page
changes), so the scope stays from page to page. The scope SHALL apply only
while the button "Organizations" is drawn, or while the organizations of the
person load: with sign-in off, for a person of one organization, or when
they cannot be read, an address with `org` SHALL narrow nothing, and the
address SHALL drop it.

#### Scenario: AC7 the scope stays across pages and in links

- **WHEN** the overseer with a scope follows "Vulnerabilities", then a CVE,
  then "Configuration items"
- **THEN** each address has the same `org`, each list follows it, and the
  links of the item list carry it

#### Scenario: A link with a scope for a person without the control

- **WHEN** a person of one unit, or anyone with sign-in off, opens an
  address with `?org=`
- **THEN** the lists are not narrowed and the address has no `org`

### Requirement: The filter of a page follows the scope

On a page that follows the scope (the item list, Vulnerabilities and the
page of a CVE, Patches and the page of an advisory, Data quality and the
page of a rule), the "Organization" filter SHALL offer only the
organizations of the scope, those under them and the shared ones, with "All
organizations shown" first, and a new scope SHALL clear it. The key
`organization` SHALL keep its meaning: one organization, exactly. A filter
of the address that these choices do not hold SHALL stay among them: its
name and "(outside the organizations shown)" for an active organization,
"Another organization (inactive or unknown)" otherwise.

#### Scenario: AC8 no two filters that contradict

- **WHEN** the scope is Demo Finance
- **THEN** the "Organization" filter of the item list does not offer Demo
  Commerce

### Requirement: The MultiSelect part

The MultiSelect part SHALL be a group of native tick boxes with its name as
a legend; with "All …", that box SHALL tick or clear every value, and SHALL
be half ticked when only some are chosen. It SHALL load on first use, with
the panel of the scope, outside the first download.

#### Scenario: AC9 "All" and the values

- **WHEN** one value of three is ticked
- **THEN** "All …" is half ticked, and ticking it ticks the three
