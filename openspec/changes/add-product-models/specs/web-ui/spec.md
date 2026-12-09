# Delta for web-ui

## ADDED Requirements

### Requirement: Lists page

The main navigation SHALL have a Lists entry. The page SHALL show each list
with its values and the attributes that use it. Administrators SHALL add
lists and values, change labels and order, and make a value inactive;
other roles SHALL only read.

#### Scenario: AC6 an administrator adds a value

- **WHEN** an administrator adds a value to the OS families and then makes
  it inactive
- **THEN** the list shows it, then shows it as inactive

### Requirement: Product models page and model pickers

The main navigation SHALL have a Product models entry. The page SHALL list
the models with their end of support and a link to the items that use
each; administrators and importers SHALL create and change models. The
item form SHALL offer the models whose kind the class allows.

#### Scenario: AC7 a new model on a new server

- **WHEN** a user creates a model, gives it to a new server and follows the
  link of the model to its items
- **THEN** the server page shows the model and its end of support, and the
  list shows the server with the model filter visible

### Requirement: End of support shown as plain text

The item page and the list SHALL show the end of support as plain text
with its date. Only an end of support that has passed SHALL use the error
colour.

#### Scenario: AC8 ended and ending soon

- **WHEN** a user opens an item whose support has ended and one whose
  support ends soon
- **THEN** the first is shown in the error colour and the second as plain
  text
