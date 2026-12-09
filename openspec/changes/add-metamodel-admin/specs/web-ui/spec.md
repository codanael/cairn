# Delta for web-ui

## ADDED Requirements

### Requirement: Data model page

The main navigation SHALL have a Data model entry. The page SHALL show the
class tree, the chosen class with its own and inherited attributes and the
relationship rules that concern it, the relationship types and the recent
changes. Administrators SHALL add and change classes, attributes, rules and
relationship types there; other roles SHALL only read.

#### Scenario: AC6 an administrator adds a class

- **WHEN** an administrator adds a class with a web address attribute on
  the Data model page, then creates an item of it
- **THEN** the item form shows the attribute with its help text, refuses
  `javascript:alert(1)`, and the item page shows the address as a link

### Requirement: Markdown shown safely

A Markdown attribute SHALL be shown as Markdown without any HTML of its own:
tags are shown as text, and only http, https and mailto links are links.

#### Scenario: AC7 no script

- **WHEN** an item has a Markdown value with an image that runs a script
  and a `javascript:` link
- **THEN** the page shows both as text, and no script runs
