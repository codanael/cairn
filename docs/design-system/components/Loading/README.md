# Loading

Skeletons for content with a known shape (tables, fact lists), a spinner with words for the rest. Shown only when loading takes longer than 300 ms.

**Markup.** `span.c-skeleton` blocks (set width inline) inside a container with `aria-busy="true"`; `div.c-loading[role="status"]` > `span.c-spinner[aria-hidden]` + words saying what is loading. Wrap either in `.c-delayed`: it stays invisible for `delay-loading` (300 ms), so fast loads show nothing.

**Buttons.** `aria-busy="true"`, spinner, present-tense label ("Saving", "Importing").

**Reduced motion.** Skeletons do not pulse; spinners turn slowly.

**Long jobs** (imports, impact on 1,000+ items) run as Jobs: show progress in words ("312 of 1,204 rows") and let people leave the page.
