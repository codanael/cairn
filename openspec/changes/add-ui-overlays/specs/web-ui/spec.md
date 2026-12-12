# Delta for web-ui

## ADDED Requirements

### Requirement: Confirmations open in a dialog that stops the page

A confirmation (delete, restore, remove, deactivate, change of access)
SHALL open in a modal dialog that holds the same form as before, with the
same title, fields and buttons. The focus SHALL go into the dialog and
stay in it. Escape SHALL cancel. A click on the backdrop SHALL do nothing.
When the dialog closes, the focus SHALL go back to the button that opened
it.

#### Scenario: AC1 the focus goes in and stays in

- **WHEN** a person presses Delete on the page of an item
- **THEN** a dialog named "Delete web-01?" (the name of the item) opens
  with the form `form.confirm`, and the focus is on its title
- **AND** Tab and Shift+Tab never move the focus out of the dialog

#### Scenario: AC2 Escape cancels

- **WHEN** the dialog is open and the person presses Escape
- **THEN** the dialog closes, nothing is deleted, and the focus is on the
  Delete button again

#### Scenario: AC3 a click on the backdrop does nothing

- **WHEN** the person has typed a reason and clicks beside the dialog
- **THEN** the dialog stays open with the reason, and the page does not
  take the click

### Requirement: Where a value comes from opens in a side panel

On the page of an item, each attribute SHALL have a button "Where does
this value come from", described by the name of the attribute. It SHALL
open a side panel from the right, named by the attribute, with the value
on the item, every claim of the sources (the shown one first) and what to
do to change the value. Escape and the close button SHALL close it, and
the focus SHALL go back to the button.

#### Scenario: AC4 the side panel of an attribute

- **WHEN** a person presses "Where does this value come from" beside the
  CPU count of an item
- **THEN** a panel named "CPU count" opens on the right edge of the window
  and says "On the item: 4"
- **AND** Escape closes it and the focus is back on the button

### Requirement: A toast is not a status message

The region of the toasts SHALL be a polite live region without
`role="status"`, so a page keeps one `role="status"` message for a
finished action.

#### Scenario: AC5 the toast region

- **WHEN** a flow shows a toast
- **THEN** it is in a region with `aria-live="polite"` and no role
