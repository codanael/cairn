# Toast

Confirms an action that finished: "Relationship added.", "1,204 rows imported."

**Markup.** One `div.c-toast-region[role="status"][aria-live="polite"]` at the end of `<body>`, bottom right. Each `.c-toast` has the `circle-check` icon, `.c-toast__text`, optional one action ("Undo", a link to the result) and a dismiss button.

**Timing.** Stays 6 seconds, longer while hovered or focused; at most 3 at a time, newest at the bottom. Enters over `duration-slow` (none with reduced motion).

**Not for errors.** An error stays until fixed: use an Inline message or a Banner. Not for information people must act on.
