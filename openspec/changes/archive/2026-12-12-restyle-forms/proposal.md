# UI overhaul, step 5: forms

## Why

Step 5 of 9 of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
People fill in forms to create and change items. Every form should look
and work the same way: the label above the field, a clear error under it,
and Save always in reach, even when a class has many attributes.

## What changes

- New shared components in `ui/src/app/ui/`, each with a style of at most
  4 kB and no literal colour:
  - `field.ts`: `div[appField]` around a native control: the label above
    it, a required mark `*` beside the label (not in it, so the name of
    the control stays the words of the label), "(optional)" in the label
    of an optional field, a hint and an error under it, or a read-only
    value as text ("Not set" when empty). The control marked `appControl`
    gets `aria-invalid`, `aria-required` and `aria-describedby` (error,
    hint, then the ids of the page). `p[appFieldError]` is an error with
    its icon; it keeps the class `field-error`.
  - `form.ts`: `form[appForm]`, one column of at most 720 px, with
    sections (`c-form__section`), rows of two short fields
    (`c-form__row`) and a quiet note (`c-form__note`).
  - `form-actions.ts`: `div[appFormActions]`, the buttons at the end of a
    form, primary first. With `sticky`, the bar stays at the bottom of the
    window, and a focused field is never hidden under it. It does not
    print.
- The item form (`ci-form.ts`): back link, page header, the class first
  (a read-only value when editing), then the item fields, the section
  "Attributes", the identifiers, the section "About this change", and the
  sticky bar with Create or Save, then Cancel. "Fields marked * are
  required." The words of every label stay the same.
- "About this change" (`change-fields.ts`): Your name, Reason and Ticket
  are fields of the design system; with `section` they are a `fieldset`
  named "About this change". Other pages use it as before.
- The forms "Add a relationship" (`rel-add.ts`) and "Change …"
  (`rel-attributes.ts`), the person and contact pickers
  (`person-picker.ts`, `contact-picker.ts`: the search box stays
  `type="search"`) and the condition builder (`condition-builder.ts`) use
  the same fields, choices and errors.
- `edit.ts` (the checks and texts of the attribute fields) does not
  change: the words of the errors stay the same.

- First download ("Initial total" of `npm run build`): 459.95 kB before,
  467.12 kB after (aim: under 500 kB). The new parts are in it, as the
  item page uses "About this change" and the relationship forms.

No back end, no migration, no API change.

## Not as planned

- No list of errors above the form: the message "Some fields need a fix
  before saving." stays, and each field shows its own error. A list would
  show each error twice on the page. On a submit with errors, the focus
  moves to the first field with an error (`focusFirstError` in
  `ui/form.ts`), so its label and its error are read and it is in view;
  without an invalid control, to the message.
- The sections of the item form are the same for every class (the
  attribute definitions have no groups to make more sections from).

## Out of scope

The forms of the other pages (steps 6 and 7), dialogs (step 8).
