# Checkbox

An on/off choice that takes effect when the form is saved, or a selection (table rows).

**Markup.** `label.c-check` > `input.c-checkbox[type="checkbox"]` + text + optional `.c-check__hint`. Groups: `fieldset.c-choices` with `legend`.

**States.** Checked: `accent` fill and `text-on-accent` tick. Indeterminate (`el.indeterminate = true`): a dash, for "some rows selected". Disabled: `bg-sunken`. Error: `aria-invalid="true"` and a `c-field__error` below.

**Keyboard.** Space toggles. The whole label is the click target.

**Don't.** Use a checkbox for a setting that applies at once: that is a Switch.
