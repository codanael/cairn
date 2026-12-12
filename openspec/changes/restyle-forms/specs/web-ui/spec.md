# Delta for web-ui

## ADDED Requirements

### Requirement: Forms use the fields, sections and action bar of the design system

A form SHALL show each label above its field, in one column of at most
720 px. A field with a wrong value SHALL show what is wrong under it, and
its control SHALL have `aria-invalid="true"` and an `aria-describedby`
that names the error. The item form SHALL show the class first, then its
sections, and end with a bar that holds Create or Save, then Cancel. The
words of the labels SHALL not change.

#### Scenario: AC1 labels above the fields

- **WHEN** a person opens the form of a new item
- **THEN** each label is above its field and starts at the same left edge
- **AND** the form is at most 720 px wide

#### Scenario: AC2 an invalid field says what is wrong

- **WHEN** a person types "many" in a number attribute and presses Create
- **THEN** the message "Some fields need a fix before saving." shows, the
  field has `aria-invalid="true"`, and its `aria-describedby` names the
  error under it, with the class `field-error`
- **AND** the focus is on that field
- **AND** nothing is saved

#### Scenario: AC3 Save stays in view on a long form

- **WHEN** the form of a class with many attributes is longer than the
  window
- **THEN** the button Create (or Save) is in view at the top of the form
  and after scrolling
- **AND** a field that gets the focus is not hidden under the bar
