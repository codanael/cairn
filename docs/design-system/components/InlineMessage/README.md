# Inline message

A message inside the content, next to what it is about: info, warning, error, success.

**Markup.** `div.c-message` (+ `--warning`, `--error`, `--success`) > icon (`info`, `triangle-alert`, `circle-alert`, `circle-check`, size `lg`) + `p.c-message__title` + `p.c-message__body` + optional `.c-message__actions` (links) + optional dismiss icon button. An error that appears after an action gets `role="alert"`.

**Writing.** Title: what happened, in a short sentence. Body: why it matters or what to do. Error: what happened + what to do, never a code alone ("The import stopped at row 214. Row 214 has no value in the Name column…").

**Don't.** Stack more than two. Use for page-wide states (that is a Banner).
