# Delta for web-ui

## ADDED Requirements

### Requirement: Components on the application page

The page of an application SHALL have a "Components" section, loaded on
first use, that lists each component with its kind, language and build
tool, its keys in the delivery tools and its instances (linked to their
pages, with their environment), and the instances of the application that
are linked to no component. With no component, it SHALL say so in plain
words and offer "New component" to a person who may create one.

#### Scenario: make a component and see it

- **WHEN** a person opens "New component" from an application, creates
  the component, adds it to the application and links an instance to it
- **THEN** the Components section of the application shows the component,
  its kind and its instance with its environment

#### Scenario: gaps

- **WHEN** an instance of the application is linked to no component
- **THEN** the section lists it under the instances not linked to one of
  its components
