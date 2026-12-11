# Delta for web-ui

## ADDED Requirements

### Requirement: APIs on the item page

The page of a component, an API or an application SHALL have an "APIs"
section, loaded on first use. On a component it SHALL list the APIs it
provides and consumes (with the attributes of each consumer link), with a
form to add one and a "Remove" on each row for a person who may link. On
an API it SHALL list the providers, the consumers with the attributes of
each link, and the other versions. On all three it SHALL draw the API map
on demand, with the graph drawing of the impact view; an optional
consumer SHALL be a dashed arrow.

#### Scenario: declare and remove a consumed API

- **WHEN** a person adds "consumes · API" with a criticality and a
  protocol on the page of a component, then removes it
- **THEN** the section lists the API with its attributes, then says that
  the component consumes no API

#### Scenario: the page of an API

- **WHEN** a person opens an API with a provider, a blocking and an
  optional consumer and another version, and shows the API map
- **THEN** the section lists them, the map draws the three components
  with one dashed arrow, and the impact of the API lists the blocking
  consumer, not the optional one
