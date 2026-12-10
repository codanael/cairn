# File drop zone

Import a file (CSV of items, a certificate) by dropping it or choosing it.

**Markup.** `.c-dropzone` > `upload` icon, `.c-dropzone__title`, a visually hidden `input[type="file"]` and a `label.c-btn.c-btn--sm` for it ("Choose file"), and a hint with limits. After choosing, replace with `.c-file` (name, rows and size, remove button).

**States.** Drag over: `.is-dragover` (solid `accent` edge, `accent-soft`). Wrong file: `aria-invalid="true"` and an error that says what to do: "servers.xlsx is not a CSV file. Save it as CSV (comma separated) and drop it again."

**Keyboard.** The Choose file button is the keyboard path; dropping is a shortcut, never the only way.
