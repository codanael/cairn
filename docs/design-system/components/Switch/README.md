# Switch

A setting that applies at once, such as "Include shared IT infrastructure" in a view.

**Markup.** `label.c-switch-row` > `button.c-switch[role="switch"][aria-checked]` + label text + `span.c-switch__state[aria-hidden]` showing "On" or "Off". The state is shown by the thumb position and the word, not colour alone.

**Keyboard.** Space and Enter toggle.

**Don't.** Use inside a form that has a Save button: use a Checkbox there.
