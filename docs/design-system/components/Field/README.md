# Field

The layout around every input: label, required mark, hint, error, and read-only value; plus form sections and the action bar.

**Markup.** `.c-field` > `label.c-field__label` (+ `span.c-field__req[aria-hidden]` "*" beside the label, not inside it, so the name of the control stays the words of the label; and `aria-required` on the control) + control + `p.c-field__hint` + `p.c-field__error` (icon `circle-alert` + text). Link hint and error with `aria-describedby`; set `aria-invalid="true"` on the control.

**Forms.** `form.c-form` (max `content-form`, 720 px, left aligned) > `p.c-form__note` "Fields marked * are required." > `fieldset.c-form__section` with `legend` > `.c-form__row` for two short fields side by side > `.c-form__actions` (sticky at the bottom: primary first, then Cancel).

**Read-only values.** A value people cannot edit here is text, not a disabled input: `p.c-field__value`, and `p.c-field__lock` with the `lock` icon saying where it is set ("Set by the vCenter sync. Change it in vCenter."). Empty values read "Not set" in `.c-field__value--empty`.

**Errors.** Validate on submit and on leaving a field, never while typing. Write what happened and what to do: "Choose an owner. Every critical item needs one person who answers for it." On submit with errors, show an error message above the form listing the fields as links, and move focus to it.

**Labels.** Above the control, so French labels have room. Cairn forms also say "(optional)" in the label of an optional field. Hints say what the label cannot (format, consequence), never repeat it.

**In Cairn.** `ui/src/app/ui/field.ts` (`div[appField]` around the native control, which gets `appControl`; `p[appFieldError]` for an error alone), `ui/src/app/ui/form.ts` (`form[appForm]`) and `ui/src/app/ui/form-actions.ts` (`div[appFormActions]`, `sticky` on a form page). An error keeps the class `field-error`. Cairn shows no list of errors above a form: the form keeps its message "Some fields need a fix before saving.", and `focusFirstError` (`ui/form.ts`) moves the focus to the first field with an error. A form with a required field marked `*` says "Fields marked `*` are required."
